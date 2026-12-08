from datetime import datetime, timedelta, timezone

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
