"""HTTP client for the Dellivery TMS.

What it handles (see docs/tms-notes.md for the observed behaviour):
- rate limit: every request first waits for the per-key limiter
- 429: wait for Retry-After, then try again
- 5xx, timeouts, connection errors: retry with exponential backoff and jitter
- other 4xx: never retried, raised as TMSError with the TMS error code
- pagination: iter_ndr() follows next_page until it is null

One client per API key. Use get_client(api_key); never assume a single global key,
because the eval hooks pass their own key.
"""
import asyncio
import logging
import random

import httpx

from app import config
from app.tms.limiter import RateLimiter

log = logging.getLogger(__name__)

MAX_TRIES = 5
BACKOFF_BASE_SECONDS = 0.5     # 0.5, 1, 2, 4 ... plus jitter
BACKOFF_MAX_SECONDS = 8.0
DEFAULT_RETRY_AFTER = 5.0      # used if a 429 has no usable Retry-After
REQUEST_TIMEOUT_SECONDS = 15.0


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
        self._http = httpx.AsyncClient(
            base_url=base_url or config.TMS_BASE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

    async def close(self) -> None:
        await self._http.aclose()

    # ---- core request loop -------------------------------------------------

    async def _request(self, method: str, path: str, *, params: dict | None = None,
                       json: dict | None = None, headers: dict | None = None) -> dict:
        last_problem = ""
        for attempt in range(1, MAX_TRIES + 1):
            await self.limiter.acquire()
            try:
                resp = await self._http.request(method, path, params=params, json=json, headers=headers)
            except httpx.TransportError as exc:      # timeouts and connection errors
                last_problem = type(exc).__name__
                resp = None

            if resp is not None:
                if resp.status_code < 400:
                    return resp.json()

                if resp.status_code == 429:
                    wait = _retry_after_seconds(resp)
                    self.limiter.block_for(wait)     # the limiter does the waiting
                    last_problem = "429"
                    log.warning("TMS rate limited, waiting %.0fs", wait)
                    continue

                if resp.status_code < 500:           # 4xx: our request is wrong, do not retry
                    code, message = _error_details(resp)
                    raise TMSError(resp.status_code, code, message)

                last_problem = str(resp.status_code)  # 5xx: retry

            if attempt < MAX_TRIES:
                backoff = min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))
                backoff += random.uniform(0, backoff / 2)   # jitter
                log.warning("TMS %s %s failed (%s), try %d of %d", method, path, last_problem, attempt, MAX_TRIES)
                await self._sleep(backoff)

        raise TMSUnavailable(f"{method} {path} failed after {MAX_TRIES} tries ({last_problem})")

    # ---- reads ---------------------------------------------------------------

    async def list_ndr(self, status: str | None = "open", page: int = 1, per_page: int = 50) -> dict:
        """One page: {"data": [...], "page", "per_page", "total", "next_page"}."""
        params = {"page": page, "per_page": per_page}
        if status:
            params["status"] = status
        return await self._request("GET", "/v1/ndr", params=params)

    async def iter_ndr(self, status: str | None = "open"):
        """Yield every NDR event, following next_page until it is null."""
        page = 1
        while page is not None:
            body = await self.list_ndr(status=status, page=page)
            for event in body["data"]:
                yield event
            page = body.get("next_page")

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
        return await self._request("POST", "/v1/webhooks", json={"url": url})

    async def create_test_ndr(self, reason_code: str, language: str | None = None,
                              customer_name: str | None = None) -> dict:
        body = {"reason_code": reason_code}
        if language:
            body["language"] = language
        if customer_name:
            body["customer_name"] = customer_name
        return await self._request("POST", "/v1/sandbox/ndr", json=body)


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


# One client (and so one limiter) per API key.
_clients: dict[str, TMSClient] = {}


def get_client(api_key: str) -> TMSClient:
    if api_key not in _clients:
        _clients[api_key] = TMSClient(api_key)
    return _clients[api_key]
