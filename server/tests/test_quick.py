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


def test_natural_points_penalty_priority():
    for text in ("read 10 points", "read for 10 points", "read worth 10 pts", "read 10points", "read 10 p"):
        r = p(text)
        assert (r["points"], r["title"]) == (10, "read"), text
    r = p("pay rent penalty of 5 high priority 20 points")
    assert (r["penalty"], r["priority"], r["points"], r["title"]) == (5, 2, 20, "pay rent")
    assert p("x 3 penalty")["penalty"] == 3 and p("x priority 1")["priority"] == 1 and p("x priority urgent")["priority"] == 1


def test_natural_project_section_label():
    r = p("fix sink in project Home section kitchen label diy tag quick")
    assert (r["project"], r["section"], r["tags"], r["title"]) == ("Home", "kitchen", ["diy", "quick"], "fix sink")
    assert p("my project")["project"] is None and p("my project")["title"] == "my project"


def test_natural_days_and_times():
    assert local(p("call mom tomorrow at 9 am")) == datetime(2026, 12, 9, 9, tzinfo=DEN)
    assert p("call mom tomorrow at 9 am")["title"] == "call mom"
    assert local(p("x tmrw morning")) == datetime(2026, 12, 9, 9, tzinfo=DEN)
    assert local(p("x tonight")) == datetime(2026, 12, 8, 20, tzinfo=DEN)
    assert local(p("x on fri at 6pm")) == datetime(2026, 12, 11, 18, tzinfo=DEN)
    assert local(p("x next week")).date() == datetime(2026, 12, 14).date()  # the coming Monday
    assert local(p("x this weekend")).date() == datetime(2026, 12, 12).date()
    assert p("walk in 2 hours")["due"] == "2026-12-08T22:00:00+00:00"
    assert local(p("x in a week")).date() == datetime(2026, 12, 15).date()
    assert p("x every weekday 7am")["repeat"] == "weekly:MO,TU,WE,TH,FR"
    assert p("x everyday")["repeat"] == "daily"
    assert p("stand by me")["title"] == "stand by me" and p("in the morning")["due"] is None


def test_effort_dread_and_first_step():
    r = p("write report fri ~45m d4 > open the doc")
    assert (r["title"], r["effort"], r["dread"], r["firstStep"]) == ("write report", 45, 4, "open the doc")
    assert p("x ~1.5h")["effort"] == 90 and p("x ~2h")["effort"] == 120 and p("x ~30min")["effort"] == 30


def test_effort_and_dread_are_exact_words_only():
    r = p("buy d3 vitamins d6 ~ ~x 45m")
    assert r["dread"] == 3 and r["title"] == "buy vitamins d6 ~ ~x 45m" and r["effort"] is None
    r = p("a > b")
    assert (r["title"], r["firstStep"]) == ("a", "b")
    assert p("a->b")["firstStep"] is None and p("a ->b")["title"] == "a ->b"


def test_planned_for():
    plan = lambda r: datetime.fromisoformat(r["scheduledAt"]).astimezone(DEN)  # noqa: E731
    r = p("report fri plan:wed@2pm 20p")
    assert r["title"] == "report" and plan(r) == datetime(2026, 12, 9, 14, tzinfo=DEN)
    assert local(r) == datetime(2026, 12, 11, 23, 59, tzinfo=DEN) and r["repeat"] is None
    assert plan(p("tidy plan:tomorrow")) == datetime(2026, 12, 9, 9, tzinfo=DEN)  # 9am without a time
    assert plan(p("tidy plan:tue")) == datetime(2026, 12, 15, 9, tzinfo=DEN)  # today's 9am has passed
    assert plan(p("x plan:2027-01-05@18:30")) == datetime(2027, 1, 5, 18, 30, tzinfo=DEN)
    assert plan(p("x plan:1/5")) == datetime(2027, 1, 5, 9, tzinfo=DEN)
    bad = p("x plan:someday plan:sat@25pm")
    assert bad["scheduledAt"] is None and bad["title"] == "x plan:someday plan:sat@25pm"
    assert p("buy milk")["scheduledAt"] is None


def test_a_line_from_quick_adds_buttons_reads_back():
    """quickLine.js writes this when a task without points was set up with quick add's buttons."""
    r = p("Renew passport 2027-01-05 18:30 weekly:TU plan:2027-01-02@09:00 @Errands /town #admin p2 !5 ~60m d3 > find it")
    assert (r["title"], r["project"], r["section"], r["tags"], r["priority"], r["penalty"]) == (
        "Renew passport", "errands", "town", ["admin"], 2, 5)
    assert (r["effort"], r["dread"], r["firstStep"], r["repeat"]) == (60, 3, "find it", "weekly:TU")
    assert local(r) == datetime(2027, 1, 5, 18, 30, tzinfo=DEN)
    assert datetime.fromisoformat(r["scheduledAt"]).astimezone(DEN) == datetime(2027, 1, 2, 9, tzinfo=DEN)


def test_a_due_time_that_has_passed_is_flagged_with_the_next_one():
    r = p("call mom today 9am")  # it's 1pm
    assert local(r).hour == 9 and r["duePast"] is True
    s = datetime.fromisoformat(r["dueSuggest"]).astimezone(DEN)
    assert (s.month, s.day, s.hour) == (12, 9, 9)
    later = p("call mom today 6pm")
    assert "duePast" not in later and "dueSuggest" not in later
    assert "duePast" not in p("gym mon 6pm")  # a weekday is always the next one
