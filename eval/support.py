"""What run_samples.py and run_regression.py share: the safety check on the
database address, and a fake TMS that speaks HTTP to the real TMSClient."""
import asyncio
import json
import sys
from datetime import date, timedelta
from urllib.parse import urlsplit

import httpx

LOCAL_HOSTS = ("localhost", "127.0.0.1")


def require_local_database(url: str, allow_remote: bool = False) -> None:
    """Stop unless the database is on this machine. The address itself is never
    printed, because it holds a password."""
    if not url:
        sys.exit("DATABASE_URL is not set. Point it at the local Postgres.")
    if urlsplit(url).hostname in LOCAL_HOSTS or allow_remote:
        return
    sys.exit("Refusing to run: DATABASE_URL does not point at localhost. "
             "(It may come from the .env file; set it in the shell to override that.)")


def error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": code}})


class FakeTMS:
    """One shipment of one TMS key, behaving as docs/tms-notes.md describes.

    `applied` holds the changes that really happened: (turn, action, payload).
    A replayed Idempotency-Key changes nothing, as in the real TMS.

    `mode` says what happens to a write:
      ok          it works
      flaky       two 503 answers, then it works
      reject      a 422 with `reject_code`
      down        503 every time, nothing applied
      lost        applied, but every answer is lost (timeout)
      lost_once   applied, only the first answer is lost
      timeout     timeout every time, nothing applied
      crash       an error nobody planned for
      hang        waits until `release` is set, then works
    """

    def __init__(self, awb: str, ndr: dict, today: date, unserviceable=()):
        self.awb, self.ndr, self.today, self.unserviceable = awb, ndr, today, unserviceable
        self.applied: list[tuple[int, str, dict]] = []
        self.attempts = 0
        self.turn = 0
        self.mode = "ok"
        self.reject_code = "BAD_SLOT"
        self.reads_down = False         # GET /shipments and /pincodes answer 503
        self.release = asyncio.Event()
        self.hanging = asyncio.Event()  # set while a write is waiting for `release`
        self._replies: dict[str, dict] = {}
        self.shipment = {"awb": awb, "status": "NDR", "payment_mode": "COD", "payment_link": None,
                         "address": dict(ndr["address"]), "next_attempt": None, "opted_out": False}

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/v1/ndr":
            return httpx.Response(200, json={"data": [self.ndr], "page": 1, "next_page": None})
        if request.method == "GET":
            if self.reads_down:
                return error(503, "UNAVAILABLE")
            if path.startswith("/v1/pincodes/"):
                pincode = path.rsplit("/", 1)[1]
                valid = len(pincode) == 6
                return httpx.Response(200, json={"pincode": pincode, "valid": valid,
                                                 "serviceable": valid and pincode not in self.unserviceable})
            return httpx.Response(200, json=self.shipment)
        return await self._write(request, path.rsplit("/", 1)[1])

    async def _write(self, request, action: str) -> httpx.Response:
        self.attempts += 1
        if self.mode == "reject":
            return error(422, self.reject_code)
        if self.mode == "down" or (self.mode == "flaky" and self.attempts <= 2):
            return error(503, "UNAVAILABLE")
        if self.mode == "timeout":
            raise httpx.ReadTimeout("no answer", request=request)
        if self.mode == "crash":
            raise RuntimeError("injected by the test")
        if self.mode == "hang":
            self.hanging.set()
            await self.release.wait()

        response = self._apply(action, json.loads(request.content), request.headers.get("Idempotency-Key"))
        if self.mode == "lost" or (self.mode == "lost_once" and self.attempts == 1):
            raise httpx.ReadTimeout("answer lost", request=request)
        return response

    def _apply(self, action: str, payload: dict, key: str | None) -> httpx.Response:
        if key in self._replies:
            return httpx.Response(200, json=self._replies[key])
        ship = self.shipment
        if ship["opted_out"] and action != "opt-out":
            return error(409, "OPTED_OUT")
        if action == "reattempt":
            day = date.fromisoformat(payload["date"])
            if not self.today <= day <= self.today + timedelta(days=3) or day.weekday() == 6:
                return error(422, "BAD_DATE")
            if payload["slot"] not in ("morning", "afternoon", "evening"):
                return error(422, "BAD_SLOT")
            ship.update(status="REATTEMPT_SCHEDULED", next_attempt={"date": payload["date"], "slot": payload["slot"]})
        elif action == "address":
            pincode = str(payload.get("pincode", ""))
            if len(pincode) != 6:
                return error(422, "BAD_PINCODE")
            if pincode in self.unserviceable:
                return error(422, "NOT_SERVICEABLE")
            ship["address"] = {**ship["address"], "landmark": None, **payload}
        elif action == "payment-mode":
            ship.update(payment_mode="PREPAID_PENDING", payment_link=f"https://pay.example/{self.awb}")
        elif action == "rto":
            ship["status"] = "RTO_CONFIRMED"
        elif action == "opt-out":
            ship["opted_out"] = True
        else:
            return error(404, "NOT_FOUND")
        self.applied.append((self.turn, action, payload))
        self._replies[key] = json.loads(json.dumps(ship))
        return httpx.Response(200, json=self._replies[key])
