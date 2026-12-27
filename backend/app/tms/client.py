"""HTTP client for the Dellivery TMS.

What it handles (see docs/tms-notes.md for the observed behaviour):
- rate limit: every request first waits for the per-key limiter
- 429: wait for Retry-After, then try again
- 5xx, timeouts, connection errors, a 2xx with an unreadable body: retry with
  exponential backoff and jitter
- other 4xx: never retried, raised as TMSError with the TMS error code
- pagination: iter_ndr() follows next_page until it is null

One client per API key. Use get_client(api_key); never assume a single global key,
because the eval hooks pass their own key. A client is small: it holds the key
and that key's rate limiter. The network connections are shared by all clients.
"""
import asyncio
import logging
import random
from collections import OrderedDict

import httpx

from app import config
from app.tms.limiter import RateLimiter

log = logging.getLogger(__name__)

MAX_TRIES = 5
BACKOFF_BASE_SECONDS = 0.5     # 0.5, 1, 2, 4 ... plus jitter
BACKOFF_MAX_SECONDS = 8.0
DEFAULT_RETRY_AFTER = 5.0      # used if a 429 has no usable Retry-After
REQUEST_TIMEOUT_SECONDS = 15.0
# How many per-key clients get_client() remembers. The key can come from the
# unauthenticated eval hook, so without a cap made-up keys would fill the memory.
MAX_CLIENTS = 50


class TMSError(Exception):
    """The TMS answered with a 4xx. The request was understood and rejected."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"TMS {status} {code}: {message}")
        self.status = status
        self.code = code          # e.g. BAD_DATE, NOT_SERVICEABLE, OPTED_OUT
        self.message = message


class TMSUnavailable(Exception):
    """All tries failed (5xx, timeout, connection error).

    For a write this means the outcome is UNCERTAIN: the TMS may have applied it
    and lost the response. writeback.py resolves that by reading the shipment.
    """


class TMSClient:
    def __init__(self, api_key: str, base_url: str | None = None,
                 limiter: RateLimiter | None = None, sleep=asyncio.sleep):
        self.limiter = limiter or RateLimiter()
        self._sleep = sleep       # injectable so tests do not really wait
        self._base_url = (base_url or config.TMS_BASE_URL).rstrip("/")
        # Sent with every request of this client. The connections are shared
        # (see _shared_http), so the key cannot live on the connection itself.
        self._auth_header = {"Authorization": f"Bearer {api_key}"}

    async def close(self) -> None:
        """Close the shared connections (used by tests). They reopen on the next request."""
        await _shared_http().aclose()

    # ---- core request loop -------------------------------------------------

    async def _request(self, method: str, path: str, *, params: dict | None = None,
                       json: dict | None = None, headers: dict | None = None,
                       safe_to_repeat: bool = True) -> dict:
        """Send one request, retrying as described at the top of this file.

        safe_to_repeat=False is for a POST without an Idempotency-Key: if we get
        no usable answer the TMS may already have acted, and sending it again
        would do the thing twice. Such a request stops instead of retrying.
        """
        url = self._base_url + path
        all_headers = {**self._auth_header, **(headers or {})}
        shown_path = _path_for_logs(path)
        last_problem = ""
        for attempt in range(1, MAX_TRIES + 1):
            await self.limiter.acquire()
            answer_lost = False     # True: the TMS may have acted, but we have no usable answer
            try:
                resp = await _shared_http().request(method, url, params=params, json=json, headers=all_headers)
            except httpx.TransportError as exc:      # timeouts and connection errors
                last_problem = type(exc).__name__
                answer_lost = True
            else:
                if resp.status_code < 400:
                    try:
                        return resp.json()
                    except ValueError:
                        # A 2xx with an empty or broken body. For us that is the
                        # same as a lost response: try again (a write repeats its
                        # idempotency key, so the TMS applies it only once).
                        last_problem = f"{resp.status_code} with an unreadable body"
                        answer_lost = True
                elif resp.status_code == 429:
                    wait = _retry_after_seconds(resp)
                    self.limiter.block_for(wait)     # the limiter does the waiting
                    last_problem = "429"
                    log.warning("TMS rate limited, waiting %.0fs", wait)
                    continue
                elif resp.status_code < 500:         # 4xx: our request is wrong, do not retry
                    code, message = _error_details(resp)
                    raise TMSError(resp.status_code, code, message)
                else:
                    last_problem = str(resp.status_code)  # 5xx: retry

            if answer_lost and not safe_to_repeat:
                break

            if attempt < MAX_TRIES:
                backoff = min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))
                backoff += random.uniform(0, backoff / 2)   # jitter
                log.warning("TMS %s %s failed (%s), try %d of %d",
                            method, shown_path, last_problem, attempt, MAX_TRIES)
                await self._sleep(backoff)

        raise TMSUnavailable(f"{method} {shown_path} failed after {attempt} tries ({last_problem})")

    # ---- reads ---------------------------------------------------------------

    async def list_ndr(self, status: str | None = "open", page: int = 1, per_page: int = 50) -> dict:
        """One page: {"data": [...], "page", "per_page", "total", "next_page"}."""
        params = {"page": page, "per_page": per_page}
        if status:
            params["status"] = status
        return await self._request("GET", "/v1/ndr", params=params)

    async def iter_ndr(self, status: str | None = "open", pause_seconds: float = 0.0):
        """Yield every NDR event, following next_page until it is null.

        pause_seconds is a wait before each further page. The poller uses it so
        that a long sweep does not use up the whole rate limit (see jobs.py).
        """
        page = 1
        while True:
            body = await self.list_ndr(status=status, page=page)
            for event in body["data"]:
                yield event
            next_page = body.get("next_page")
            # Stop on null, and also on anything that does not move forward:
            # a TMS that kept answering "next_page: 1" would loop for ever.
            if not isinstance(next_page, int) or next_page <= page:
                return
            page = next_page
            if pause_seconds:
                await self._sleep(pause_seconds)

    async def get_ndr(self, awb: str) -> dict | None:
        """The NDR event for one shipment (has the customer details), or None."""
        body = await self._request("GET", "/v1/ndr", params={"awb": awb})
        return body["data"][0] if body["data"] else None

    async def get_shipment(self, awb: str) -> dict:
        return await self._request("GET", f"/v1/shipments/{awb}")

    async def check_pincode(self, pincode: str) -> dict:
        """{"pincode", "valid", "serviceable"}. Only call with 6 digits; letters give a 404."""
        return await self._request("GET", f"/v1/pincodes/{pincode}")

    # ---- writes --------------------------------------------------------------

    async def write(self, awb: str, action: str, payload: dict, idempotency_key: str) -> dict:
        """POST one write. action is the path segment: reattempt, address,
        payment-mode, rto or opt-out. The same key is reused on every retry,
        so the TMS applies the change once."""
        return await self._request(
            "POST", f"/v1/shipments/{awb}/{action}",
            json=payload, headers={"Idempotency-Key": idempotency_key},
        )

    async def register_webhook(self, url: str) -> dict:
        # No Idempotency-Key here, so a repeat could register the URL twice.
        return await self._request("POST", "/v1/webhooks", json={"url": url}, safe_to_repeat=False)

    async def create_test_ndr(self, reason_code: str, language: str | None = None,
                              customer_name: str | None = None) -> dict:
        body = {"reason_code": reason_code}
        if language:
            body["language"] = language
        if customer_name:
            body["customer_name"] = customer_name
        # No Idempotency-Key here, so a repeat after a lost answer would create a second NDR.
        return await self._request("POST", "/v1/sandbox/ndr", json=body, safe_to_repeat=False)


def _retry_after_seconds(resp: httpx.Response) -> float:
    try:
        return max(1.0, float(resp.headers["Retry-After"]))
    except (KeyError, ValueError):
        return DEFAULT_RETRY_AFTER


def _error_details(resp: httpx.Response) -> tuple[str, str]:
    """TMS errors look like {"error": {"code": "...", "message": "..."}}."""
    try:
        error = resp.json()["error"]
        return error["code"], error["message"]
    except (ValueError, KeyError, TypeError):
        return "UNKNOWN", resp.text[:200]


def _path_for_logs(path: str) -> str:
    """The path as it may appear in a log line or an error message.

    A pincode is customer data and must not be logged, so the pincode route is
    shown without it. Other paths hold at most an AWB, which is allowed.
    """
    if path.startswith("/v1/pincodes/"):
        return "/v1/pincodes/******"
    return path


# One set of network connections for every key. A separate httpx client per key
# cost about 740 KB and half a second each, far too much on a 512 MB host when
# the key comes from a request. The key travels in each request's header instead.
_http: httpx.AsyncClient | None = None


def _shared_http() -> httpx.AsyncClient:
    global _http
    if _http is None or _http.is_closed:
        _http = httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)
    return _http


# One client (and so one limiter) per API key, most recently used last.
_clients: OrderedDict[str, TMSClient] = OrderedDict()


def get_client(api_key: str) -> TMSClient:
    if api_key not in _clients:
        _clients[api_key] = TMSClient(api_key)
    _clients.move_to_end(api_key)           # mark as used just now
    while len(_clients) > MAX_CLIENTS:
        # Forget the key that was used longest ago. If it comes back it gets a
        # new limiter; at worst the TMS answers 429 once and we wait as usual.
        _clients.popitem(last=False)
    return _clients[api_key]
