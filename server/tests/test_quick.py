from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from bounty.quick import parse_line

DEN = ZoneInfo("America/Denver")
NOW = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)  # Tue Dec 8, 1pm in Denver


def p(text):
    return parse_line(text, NOW, DEN)


def local(r):
    return datetime.fromisoformat(r["due"]).astimezone(DEN)


def test_the_example_line():
    r = p("gym mon wed fri 6pm 40p #health")
    assert (r["title"], r["points"], r["tags"], r["repeat"]) == ("gym", 40, ["health"], "weekly:MO,WE,FR")
    assert local(r) == datetime(2026, 12, 9, 18, tzinfo=DEN)  # the next of the three, Wed 6pm


def test_plain_text_is_just_a_title():
    r = p("buy milk")
    assert r["title"] == "buy milk" and r["points"] is None and r["due"] is None and r["repeat"] is None


def test_days_and_times():
    assert local(p("call mom tomorrow 9am 10p")) == datetime(2026, 12, 9, 9, tzinfo=DEN)
    assert local(p("x 6pm")) == datetime(2026, 12, 8, 18, tzinfo=DEN)      # later today
    assert local(p("x 9am")) == datetime(2026, 12, 9, 9, tzinfo=DEN)       # already passed: tomorrow
    assert local(p("x 18:30")) == datetime(2026, 12, 8, 18, 30, tzinfo=DEN)
    assert local(p("x fri")) == datetime(2026, 12, 11, 23, 59, tzinfo=DEN)  # one weekday: one due date
    assert p("x fri")["repeat"] is None
    assert local(p("x 2026-12-24 noon")) == datetime(2026, 12, 24, 12, tzinfo=DEN)
    assert local(p("x 1/15")) == datetime(2027, 1, 15, 23, 59, tzinfo=DEN)
    assert p("walk +2h")["due"] == "2026-12-08T22:00:00+00:00"


def test_repeats():
    assert p("x daily 8am")["repeat"] == "daily"
    assert p("x every 3 days")["repeat"] == "every:3"
    assert p("x every tue 7pm")["repeat"] == "weekly:TU"
    assert local(p("x every tue 7pm")) == datetime(2026, 12, 8, 19, tzinfo=DEN)
    assert p("x weekly fri")["repeat"] == "weekly:FR"
    assert p("x weekly")["repeat"] == f"weekly:TU" and p("x weekly")["due"]  # from today's weekday
    assert p("x monthly 1/15")["repeat"] == "monthly:15"
    assert p("x weekly:MO,TH 6pm")["repeat"] == "weekly:MO,TH"
    assert p("x every:2")["repeat"] == "every:2"
    assert p("x weekly:XX")["repeat"] is None  # a bad rule stays in the title
    assert "weekly:XX" in p("x weekly:XX")["title"]


def test_points_penalty_project():
    r = p("pay rent 20pts !5 @home #bills #money")
    assert (r["points"], r["penalty"], r["project"], r["tags"], r["title"]) == (20, 5, "home", ["bills", "money"], "pay rent")
    assert p("2.5p x")["points"] == 2.5


def test_odd_words_stay_in_the_title():
    for text in ("40pm thing", "13pm", "25:00 x", "0p x", "2026-13-40 x", "version 2 of it", "every other thing"):
        r = p(text)
        assert r["points"] is None and r["due"] is None, text
        assert r["title"] == text, text


def test_no_timezone_means_utc():
    r = parse_line("x tomorrow 9am", NOW, None)
    assert r["due"] == "2026-12-09T09:00:00+00:00"
