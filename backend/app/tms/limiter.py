"""Rate limiter for the TMS: at most N requests in any rolling 60 seconds.

The sandbox allows 30 requests per fixed minute and counts failed requests too.
We stay at 25 in any rolling minute, which can never exceed 30 in a fixed one.
There is one limiter per API key (see client.py).

RollingMinuteCap is the other kind of limit: it never waits, it says no. Our own
endpoints use it to refuse a flood of requests.
"""
import asyncio
import time
from collections import deque


class RateLimiter:
    def __init__(self, max_requests: int = 25, window_seconds: float = 60.0,
                 clock=time.monotonic, sleep=asyncio.sleep):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock          # injectable so tests do not really wait
        self._sleep = sleep
        self._sent_at: deque[float] = deque()   # times of recent requests
        self._blocked_until = 0.0               # set when the TMS says 429
        self._lock = asyncio.Lock()             # one caller at a time

    async def acquire(self) -> None:
        """Wait until one more request is allowed, then record it."""
        async with self._lock:
            while True:
                now = self._clock()
                # Forget requests that have left the window.
                while self._sent_at and now - self._sent_at[0] >= self.window_seconds:
                    self._sent_at.popleft()

                if now < self._blocked_until:
                    wait = self._blocked_until - now
                elif len(self._sent_at) >= self.max_requests:
                    wait = self._sent_at[0] + self.window_seconds - now
                else:
                    self._sent_at.append(now)
                    return
                await self._sleep(wait)

    def block_for(self, seconds: float) -> None:
        """Called on a 429: nobody may send until Retry-After has passed."""
        self._blocked_until = max(self._blocked_until, self._clock() + seconds)


class RollingMinuteCap:
    """Counts what happened in the last 60 seconds and refuses more than `per_minute`."""

    def __init__(self, per_minute: int, clock=time.monotonic):
        self.per_minute = per_minute
        self._clock = clock
        self._times: deque[float] = deque()

    def allow(self) -> bool:
        """True, and the call is counted, if there is room in the last minute."""
        self._forget_old()
        if len(self._times) >= self.per_minute:
            return False
        self._times.append(self._clock())
        return True

    def is_idle(self) -> bool:
        """True when nothing was counted in the last minute."""
        self._forget_old()
        return not self._times

    def _forget_old(self) -> None:
        now = self._clock()
        while self._times and now - self._times[0] >= 60:
            self._times.popleft()
