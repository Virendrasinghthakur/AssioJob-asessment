"""Re-attempt date rules, all in Indian Standard Time.

The client brief says: a re-attempt can be booked for today up to 3 days ahead,
and never on a Sunday. This module is the single place that knows that rule.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MAX_DAYS_AHEAD = 3

# date.weekday() numbers Monday as 0, so Sunday is 6.
SUNDAY = 6


def today_ist(now: datetime | None = None) -> date:
    """Return today's calendar date in India.

    `now` is only passed by tests. A datetime without a timezone is taken to
    be UTC, because that is how the database stores timestamps.
    """
    if now is None:
        now = datetime.now(IST)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(IST).date()


def is_valid_reattempt_date(day: date, today: date) -> bool:
    """True when `day` is inside today..today+3 and is not a Sunday."""
    last_day = today + timedelta(days=MAX_DAYS_AHEAD)
    if day < today or day > last_day:
        return False
    return day.weekday() != SUNDAY


def next_valid_date(day: date, today: date) -> date | None:
    """First valid day on or after `day`, or None if the window has none.

    A day in the past is clamped to today, so "yesterday" becomes "today".
    """
    candidate = max(day, today)
    last_day = today + timedelta(days=MAX_DAYS_AHEAD)
    while candidate <= last_day:
        if is_valid_reattempt_date(candidate, today):
            return candidate
        candidate += timedelta(days=1)
    return None


def date_for_offset(offset: int, today: date) -> date:
    """Turn the parser's day_offset (0 = today, 1 = tomorrow) into a date."""
    return today + timedelta(days=offset)
