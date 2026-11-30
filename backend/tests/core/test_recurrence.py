"""app/schedules/recurrence.py: next fire time across time zones and DST."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as S

import pytest

from app.schedules import recurrence as rec

UTC = timezone.utc


def daily(t="09:00", tz="Asia/Tashkent"):
    return S(kind="daily", time_of_day=t, weekdays=None, interval_minutes=None, timezone=tz)


def weekly(days, t="09:00", tz="Asia/Tashkent"):
    return S(kind="weekly", time_of_day=t, weekdays=days, interval_minutes=None, timezone=tz)


def interval(m):
    return S(kind="interval", time_of_day=None, weekdays=None, interval_minutes=m, timezone="UTC")


def u(*a):
    return datetime(*a, tzinfo=UTC)


def test_daily_tashkent_utc_plus_5():
    # 09:00 Tashkent = 04:00 UTC
    assert rec.next_run(daily(), u(2026, 11, 30, 3, 0)) == u(2026, 11, 30, 4, 0)
    assert rec.next_run(daily(), u(2026, 11, 30, 4, 0)) == u(2026, 12, 1, 4, 0)  # strictly after
    assert rec.next_run(daily(), u(2026, 11, 30, 5, 0)) == u(2026, 12, 1, 4, 0)


def test_naive_after_is_utc():
    assert rec.next_run(daily(), datetime(2026, 11, 30, 3, 0)) == u(2026, 11, 30, 4, 0)


def test_local_date_differs_from_utc_date():
    # 23:30 UTC on Nov 30 is already Dec 1 04:30 in Tashkent; 06:00 local Dec 1 = 01:00 UTC Dec 1
    assert rec.next_run(daily("06:00"), u(2026, 11, 30, 23, 30)) == u(2026, 12, 1, 1, 0)
    # a zone behind UTC: 20:00 in Los Angeles (PST, UTC-8) = 04:00 UTC next day
    assert rec.next_run(daily("20:00", "America/Los_Angeles"), u(2026, 12, 1, 3, 0)) == u(2026, 12, 1, 4, 0)


def test_weekly_picks_next_allowed_day():
    # 2026-11-30 is a Monday
    s = weekly([2, 4])  # Wed, Fri
    assert rec.next_run(s, u(2026, 11, 30, 10, 0)) == u(2026, 12, 2, 4, 0)
    assert rec.next_run(s, u(2026, 12, 2, 4, 0)) == u(2026, 12, 4, 4, 0)
    assert rec.next_run(weekly([0]), u(2026, 11, 30, 4, 0)) == u(2026, 12, 7, 4, 0)


def test_dst_spring_forward_gap():
    # New York, 2026-03-08: 02:00 -> 03:00. 02:30 does not exist: fires just after the gap (03:30 EDT = 07:30 UTC)
    s = daily("02:30", "America/New_York")
    assert rec.next_run(s, u(2026, 3, 8, 5, 0)) == u(2026, 3, 8, 7, 30)
    # the day before is still EST (UTC-5)
    assert rec.next_run(s, u(2026, 3, 7, 5, 0)) == u(2026, 3, 7, 7, 30)
    # the day after is EDT (UTC-4)
    assert rec.next_run(s, u(2026, 3, 8, 8, 0)) == u(2026, 3, 9, 6, 30)


def test_dst_fall_back_fires_once_at_first_occurrence():
    # New York, 2026-11-01: 02:00 EDT -> 01:00 EST. 01:30 happens twice; fires at the first (EDT, 05:30 UTC)
    s = daily("01:30", "America/New_York")
    first = rec.next_run(s, u(2026, 11, 1, 4, 0))
    assert first == u(2026, 11, 1, 5, 30)
    # after the first fire the next one is the next day, not the repeated 01:30 EST (06:30 UTC)
    assert rec.next_run(s, first) == u(2026, 11, 2, 6, 30)


def test_dst_keeps_local_wall_time_in_europe():
    s = daily("09:00", "Europe/Berlin")
    assert rec.next_run(s, u(2026, 3, 28, 12, 0)) == u(2026, 3, 29, 7, 0)  # CEST from Mar 29
    assert rec.next_run(s, u(2026, 3, 27, 12, 0)) == u(2026, 3, 28, 8, 0)  # still CET


def test_interval_with_and_without_anchor():
    s = interval(60)
    assert rec.next_run(s, u(2026, 1, 1, 10, 0)) == u(2026, 1, 1, 11, 0)
    # anchor keeps the cadence: 10:00 + k*60 strictly after 12:15 -> 13:00
    assert rec.next_run(s, u(2026, 1, 1, 12, 15), anchor=u(2026, 1, 1, 10, 0)) == u(2026, 1, 1, 13, 0)
    assert rec.next_run(s, u(2026, 1, 1, 12, 0), anchor=datetime(2026, 1, 1, 10, 0)) == u(2026, 1, 1, 13, 0)
    # an anchor in the future is the next run
    assert rec.next_run(s, u(2026, 1, 1, 9, 0), anchor=u(2026, 1, 1, 10, 0)) == u(2026, 1, 1, 10, 0)


def test_errors():
    with pytest.raises(ValueError):
        rec.next_run(S(kind="hourly", timezone="UTC"), u(2026, 1, 1))
    with pytest.raises(ValueError):
        rec.next_run(weekly([]), u(2026, 1, 1))
    with pytest.raises(ValueError):
        rec.next_run(daily(tz="Mars/Olympus"), u(2026, 1, 1))
    for bad in ("", None, 5, "../../etc/passwd"):
        with pytest.raises(ValueError):
            rec.zone(bad)


def test_describe_and_local_str():
    assert rec.describe(interval(60)) == "every 1 hour(s)"
    assert rec.describe(interval(2880)) == "every 2 day(s)"
    assert rec.describe(interval(90)) == "every 90 minutes"
    assert rec.describe(weekly([4, 0])) == "every Mon, Fri at 09:00 (Asia/Tashkent)"
    assert rec.describe(daily()) == "every day at 09:00 (Asia/Tashkent)"
    assert rec.local_str(None, "UTC") is None
    assert rec.local_str(u(2026, 11, 30, 4, 0), "Asia/Tashkent") == "2026-11-30 09:00 (Mon)"
    assert rec.local_str(u(2026, 11, 30, 4, 0), "bad/zone") == "2026-11-30 04:00 (Mon)"
    assert rec.as_utc(datetime(2026, 1, 1, 5, tzinfo=timezone(timedelta(hours=5)))) == u(2026, 1, 1, 0)
