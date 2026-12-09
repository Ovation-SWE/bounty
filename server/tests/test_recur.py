from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from bounty import recur

TZ = timezone(timedelta(hours=1))


def test_normalize():
    assert recur.normalize("Daily") == "daily"
    assert recur.normalize("every:1") == "daily"
    assert recur.normalize("weekly:fr,mo") == "weekly:MO,FR"
    assert recur.normalize(None) is None
    with pytest.raises(recur.RuleError):
        recur.normalize("weekly:XX")


def test_next_due_keeps_time_and_offset():
    t = datetime(2026, 12, 7, 18, 30, tzinfo=TZ)  # a Monday
    assert recur.next_due("daily", t) == datetime(2026, 12, 8, 18, 30, tzinfo=TZ)
    assert recur.next_due("every:3", t) == datetime(2026, 12, 10, 18, 30, tzinfo=TZ)
    assert recur.next_due("weekly:MO,TH", t) == datetime(2026, 12, 10, 18, 30, tzinfo=TZ)
    assert recur.next_due("weekly:MO", t) == datetime(2026, 12, 14, 18, 30, tzinfo=TZ)


def test_monthly_clamps_and_wraps_year():
    assert recur.next_due("monthly:31", datetime(2027, 1, 31, tzinfo=TZ)) == datetime(2027, 2, 28, tzinfo=TZ)
    assert recur.next_due("monthly:15", datetime(2026, 12, 15, tzinfo=TZ)) == datetime(2027, 1, 15, tzinfo=TZ)


def test_after_skips_missed():
    t = datetime(2026, 12, 1, 9, tzinfo=TZ)
    assert recur.after("daily", t, datetime(2026, 12, 7, 10, tzinfo=TZ)) == datetime(2026, 12, 8, 9, tzinfo=TZ)


DEN = ZoneInfo("America/Denver")
UTC = timezone.utc


def test_evening_repeats_keep_the_local_day():
    # Mon Dec 7, 6pm Denver (MST) is Tue 01:00 UTC; repeating on the UTC date would land on the wrong day.
    mon = datetime(2026, 12, 8, 1, 0, tzinfo=UTC)
    assert mon.astimezone(DEN).weekday() == 0
    assert recur.next_due("weekly:MO", mon, DEN) == datetime(2026, 12, 14, 18, tzinfo=DEN)
    assert recur.next_due("weekly:MO,WE", mon, DEN) == datetime(2026, 12, 9, 18, tzinfo=DEN)
    # Without a zone the rule runs on the UTC date: Monday 01:00 UTC is Sunday 6pm in Denver (the old bug).
    assert recur.next_due("weekly:MO", mon) == datetime(2026, 12, 14, 1, tzinfo=UTC)
    jan15 = datetime(2027, 1, 16, 1, 0, tzinfo=UTC)  # Jan 15, 6pm Denver
    assert recur.next_due("monthly:15", jan15, DEN) == datetime(2027, 2, 15, 18, tzinfo=DEN)


def test_daily_keeps_six_pm_across_the_march_clock_change():
    sat = datetime(2027, 3, 13, 18, tzinfo=DEN)  # MST; clocks go forward on Sunday the 14th
    nxt = recur.next_due("daily", sat.astimezone(UTC), DEN)
    assert nxt == datetime(2027, 3, 14, 18, tzinfo=DEN) == datetime(2027, 3, 15, 0, tzinfo=UTC)  # 6pm MDT, not 7pm


def test_zone_validation():
    assert recur.zone(None) is None
    assert recur.zone("America/Denver") is not None
    with pytest.raises(recur.RuleError):
        recur.zone("Mars/Olympus")
