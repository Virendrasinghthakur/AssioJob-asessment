from datetime import date, datetime, timedelta, timezone

from app.agent import dates

WEDNESDAY = date(2026, 12, 23)
THURSDAY = date(2026, 12, 24)
FRIDAY = date(2026, 12, 25)
SATURDAY = date(2026, 12, 26)
SUNDAY = date(2026, 12, 27)
MONDAY = date(2026, 12, 28)


def test_constants():
    assert dates.MAX_DAYS_AHEAD == 3
    assert str(dates.IST) == "Asia/Kolkata"


def test_today_ist_uses_indian_calendar_day():
    # 20:00 UTC on the 23rd is already 01:30 on the 24th in India.
    late_utc = datetime(2026, 12, 23, 20, 0, tzinfo=timezone.utc)
    assert dates.today_ist(late_utc) == THURSDAY
    early_utc = datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc)
    assert dates.today_ist(early_utc) == WEDNESDAY


def test_today_ist_treats_naive_datetime_as_utc():
    assert dates.today_ist(datetime(2026, 12, 23, 20, 0)) == THURSDAY


def test_today_ist_accepts_ist_datetime():
    now = datetime(2026, 12, 23, 23, 59, tzinfo=dates.IST)
    assert dates.today_ist(now) == WEDNESDAY


def test_today_ist_without_argument_returns_a_date():
    assert isinstance(dates.today_ist(), date)


def test_valid_window_is_today_to_three_days_ahead():
    assert dates.is_valid_reattempt_date(WEDNESDAY, WEDNESDAY)
    assert dates.is_valid_reattempt_date(THURSDAY, WEDNESDAY)
    assert dates.is_valid_reattempt_date(SATURDAY, WEDNESDAY)
    assert not dates.is_valid_reattempt_date(WEDNESDAY - timedelta(days=1), WEDNESDAY)
    assert not dates.is_valid_reattempt_date(SUNDAY, WEDNESDAY)       # 4 days ahead and a Sunday
    assert not dates.is_valid_reattempt_date(MONDAY, WEDNESDAY)       # too far


def test_sunday_inside_the_window_is_invalid():
    assert not dates.is_valid_reattempt_date(SUNDAY, FRIDAY)
    assert not dates.is_valid_reattempt_date(SUNDAY, SUNDAY)
    assert dates.is_valid_reattempt_date(MONDAY, FRIDAY)


def test_next_valid_date_keeps_a_valid_day():
    assert dates.next_valid_date(THURSDAY, WEDNESDAY) == THURSDAY


def test_next_valid_date_skips_sunday():
    assert dates.next_valid_date(SUNDAY, FRIDAY) == MONDAY
    assert dates.next_valid_date(SUNDAY, SUNDAY) == MONDAY


def test_next_valid_date_clamps_the_past_to_today():
    assert dates.next_valid_date(WEDNESDAY - timedelta(days=5), WEDNESDAY) == WEDNESDAY


def test_next_valid_date_is_none_outside_the_window():
    assert dates.next_valid_date(MONDAY, WEDNESDAY) is None
    # Sunday is the last day of Thursday's window, so nothing valid follows it.
    assert dates.next_valid_date(SUNDAY, THURSDAY) is None


def test_date_for_offset():
    assert dates.date_for_offset(0, WEDNESDAY) == WEDNESDAY
    assert dates.date_for_offset(1, WEDNESDAY) == THURSDAY
    assert dates.date_for_offset(2, WEDNESDAY) == FRIDAY
    assert dates.date_for_offset(9, WEDNESDAY) == date(2027, 1, 1)
