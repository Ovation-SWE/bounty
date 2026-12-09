"""The ICS calendar feed and its separate listener."""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from bounty import calendar_feed
from bounty.calendar_feed import create_calendar_app, escape, fold
from bounty.db import now
from conftest import pair_app

# --- a small RFC 5545 reader: enough to check what we write -----------------------------------------------


def unescape(v: str) -> str:
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m[1] in "nN" else m[1], v)


def parse_ics(text: str) -> dict:
    """Check the framing (CRLF, 75-octet folding, balanced BEGIN/END, required properties) and return
    {"props": {...}, "events": [{name: value}]} with text values unescaped."""
    assert text.endswith("\r\n")
    physical = text[:-2].split("\r\n")
    assert all("\n" not in p and "\r" not in p for p in physical)
    assert all(len(p.encode()) <= 75 for p in physical), "a line is longer than 75 octets"
    lines: list[str] = []
    for p in physical:
        if p.startswith(" "):
            lines[-1] += p[1:]
        else:
            lines.append(p)
    stack, cal, events = [], {}, []
    for line in lines:
        name, _, value = line.partition(":")
        assert _, f"no colon in {line!r}"
        key = name.split(";")[0]
        if key == "BEGIN":
            stack.append(value)
            if value == "VEVENT":
                events.append({})
            continue
        if key == "END":
            assert stack.pop() == value
            continue
        target = events[-1] if stack[-1] == "VEVENT" else cal
        target[name] = unescape(value) if key in ("SUMMARY", "DESCRIPTION", "X-WR-CALNAME") else value
    assert not stack
    for k in ("VERSION", "PRODID", "REFRESH-INTERVAL;VALUE=DURATION", "X-PUBLISHED-TTL"):
        assert k in cal, k
    for e in events:
        for k in ("UID", "DTSTAMP", "SUMMARY"):
            assert k in e, k
        assert "DTSTART" in e or "DTSTART;VALUE=DATE" in e
    return {"props": cal, "events": events}


# --- fixtures ------------------------------------------------------------------------------------------

@pytest.fixture
def cal(store):
    return TestClient(create_calendar_app(store))


def feed(owner, privacy="title"):
    r = owner.post("/api/calendar/feeds", json={"privacy": privacy})
    assert r.status_code == 200, r.text
    return r.json()


def soon(hours=2):
    return (now() + timedelta(hours=hours)).isoformat()


# --- text ----------------------------------------------------------------------------------------------

def test_escape_and_fold():
    assert escape("a,b;c\\d\ne\r\nf\x07") == "a\\,b\\;c\\\\d\\ne\\nf"
    long = "SUMMARY:" + "é" * 100
    folded = fold(long)
    parts = folded.split("\r\n")
    assert all(len(p.encode()) <= 75 for p in parts) and all(p.startswith(" ") for p in parts[1:])
    assert "".join([parts[0]] + [p[1:] for p in parts[1:]]) == long  # no character was split
    assert fold("short") == "short"


# --- the feed ------------------------------------------------------------------------------------------

def test_feed_lists_open_tasks_with_due_times(owner, cal, store):
    a = owner.post("/api/tasks", json={"title": "Gym, legs; day", "points": 10, "due": soon(), "notes": "secret"}).json()
    b = owner.post("/api/tasks", json={"title": "Done one", "points": 1, "due": soon()}).json()
    owner.post("/api/tasks", json={"title": "No date", "points": 1})
    owner.post(f"/api/tasks/{b['id']}/done")
    f = feed(owner)
    assert f["token"].startswith("bty_cal_") and f["path"] == f"/cal/{f['token']}.ics" and f["url"] is None
    r = cal.get(f["path"])
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/calendar")
    assert r.headers["cache-control"] == "private, max-age=300"
    assert "set-cookie" not in r.headers
    ics = parse_ics(r.text)
    assert ics["props"]["REFRESH-INTERVAL;VALUE=DURATION"] == "PT15M" and ics["props"]["X-PUBLISHED-TTL"] == "PT15M"
    [e] = ics["events"]
    assert e["UID"] == f"task-{a['id']}@bounty" and e["SUMMARY"] == "Gym, legs; day"
    assert e["DURATION"] == "PT30M" and re.fullmatch(r"\d{8}T\d{6}Z", e["DTSTART"])
    assert "DESCRIPTION" not in e and "secret" not in r.text and "10 points" not in r.text  # title only
    # a finished task drops out; a deleted one too
    owner.post(f"/api/tasks/{a['id']}/done")
    assert parse_ics(cal.get(f["path"]).text)["events"] == []


def test_all_day_tasks(owner, cal):
    owner.patch("/api/settings", json={"timezone": "UTC"})
    owner.post("/api/tasks", json={"title": "Some day", "points": 1, "due": "2030-05-04T23:59:00Z"})
    [e] = parse_ics(cal.get(feed(owner)["path"]).text)["events"]
    assert e["DTSTART;VALUE=DATE"] == "20300504" and e["DTEND;VALUE=DATE"] == "20300505"


def test_privacy_modes(owner, cal):
    owner.post("/api/tasks", json={"title": "Therapy", "points": 12, "penalty": 3, "due": soon(),
                                   "notes": "Line one\nLine, two", "project": "Health", "tags": ["me"]})
    busy, title, full = feed(owner, "busy"), feed(owner, "title"), feed(owner, "full")
    [e] = parse_ics(cal.get(busy["path"]).text)["events"]
    assert e["SUMMARY"] == "Busy" and "Therapy" not in cal.get(busy["path"]).text
    [e] = parse_ics(cal.get(title["path"]).text)["events"]
    assert e["SUMMARY"] == "Therapy" and "DESCRIPTION" not in e and "CATEGORIES" not in e
    [e] = parse_ics(cal.get(full["path"]).text)["events"]
    assert e["SUMMARY"] == "Therapy"
    assert e["DESCRIPTION"] == "Line one\nLine, two\n\n12 points, 3 penalty if missed\n\nProject: Health"
    assert e["CATEGORIES"] == "Health,me"
    # privacy can change on an existing link
    owner.patch(f"/api/calendar/feeds/{full['id']}", json={"privacy": "busy"})
    assert "Therapy" not in cal.get(full["path"]).text
    assert owner.post("/api/calendar/feeds", json={"privacy": "everything"}).status_code == 400


def test_long_and_unicode_titles_fold(owner, cal):
    owner.post("/api/tasks", json={"title": "Ünïcödé " * 30, "points": 1, "due": soon()})
    [e] = parse_ics(cal.get(feed(owner)["path"]).text)["events"]
    assert e["SUMMARY"] == ("Ünïcödé " * 30).strip()


def test_tokens_are_stored_hashed_and_revocable(owner, cal, store):
    f = feed(owner)
    assert f["token"] not in str([tuple(r) for r in store.all("SELECT * FROM cal_feeds")])
    assert [x["id"] for x in owner.get("/api/calendar/feeds").json()["feeds"]] == [f["id"]]
    assert "token" not in owner.get("/api/calendar/feeds").json()["feeds"][0]
    new = owner.post(f"/api/calendar/feeds/{f['id']}/regenerate").json()
    assert new["token"] != f["token"] and new["privacy"] == f["privacy"]
    assert cal.get(f["path"]).status_code == 404
    assert cal.get(new["path"]).status_code == 200
    assert owner.delete(f"/api/calendar/feeds/{new['id']}").json()["revoked"]
    assert cal.get(new["path"]).status_code == 404
    assert owner.get("/api/calendar/feeds").json()["feeds"] == []


def test_url_uses_the_public_address(owner):
    owner.patch("/api/settings", json={"calendarUrl": "https://nas.tailnet.ts.net:8443/"})
    f = feed(owner)
    assert f["url"] == f"https://nas.tailnet.ts.net:8443/cal/{f['token']}.ics"


# --- what reaches what ---------------------------------------------------------------------------------

def test_calendar_app_serves_nothing_but_the_feed(owner, cal):
    f = feed(owner)
    assert cal.get("/healthz").status_code == 200
    for path in ("/", "/api/hello", "/api/tasks", "/index.html", "/app.js", "/cal/", f"/cal/{f['token']}",
                 f"/cal/{f['token']}.ics/x", "/api/v1/wallet"):
        r = cal.get(path)
        assert r.status_code == 404, path
        assert "set-cookie" not in r.headers
    assert cal.post(f["path"]).status_code == 404
    assert cal.delete(f["path"]).status_code == 404
    head = cal.head(f["path"])
    assert head.status_code == 200 and head.content == b""


def test_main_app_does_not_serve_the_feed(owner, client):
    f = feed(owner)
    assert owner.get(f["path"]).status_code == 404
    assert client.get(f["path"]).status_code == 404
    assert client.get("/cal/").status_code == 404


def test_other_tokens_cannot_read_a_feed_and_feed_tokens_reach_nothing_else(owner, client, cal):
    f = feed(owner)
    user_token = owner.post("/api/login", json={"name": "me", "password": "owner-pass"}).json()["token"]
    app_token = pair_app(owner, client)
    invite = owner.post("/api/invites", json={"label": "Sam"}).json()["token"]
    for t in (user_token, app_token, invite):
        assert cal.get(f"/cal/{t}.ics").status_code == 404
        assert cal.get(f["path"].replace(f["token"], t)).status_code == 404
    # a feed token is not a login, an app token or an invite
    bearer = {"Authorization": f"Bearer {f['token']}"}
    assert client.get("/api/tasks", headers=bearer).status_code == 401
    assert client.get("/api/export", headers=bearer).status_code == 401
    assert client.get("/api/v1/wallet", headers=bearer).status_code == 401
    assert client.get(f"/api/inbox/{f['token']}").status_code == 404
    c = TestClient(client.app, cookies={"bounty_session": f["token"]})
    assert c.get("/api/me").status_code == 401


def test_each_member_has_their_own_feeds(owner, partner, client, store):
    """Feeds are per member: one member's feed shows only their tasks, and others can't see or revoke it."""
    owner.post("/api/tasks", json={"title": "Mine", "points": 1, "due": "2030-01-01T10:00:00Z"})
    partner.post("/api/tasks", json={"title": "Theirs", "points": 1, "due": "2030-01-01T11:00:00Z"})
    mine = feed(owner)
    assert partner.get("/api/calendar/feeds").json()["feeds"] == []
    assert partner.delete(f"/api/calendar/feeds/{mine['id']}").status_code == 404
    body = TestClient(create_calendar_app(store)).get(mine["path"]).text
    assert "Mine" in body and "Theirs" not in body
    assert client.get("/api/calendar/feeds").status_code == 401


# --- rate limiting --------------------------------------------------------------------------------------

def test_rate_limit_per_ip(owner, store):
    clock = {"t": 0.0}
    cal = TestClient(create_calendar_app(store, rate=1, burst=3, clock=lambda: clock["t"]), client=("127.0.0.1", 50000))
    path = feed(owner)["path"]
    assert [cal.get(path).status_code for _ in range(4)] == [200, 200, 200, 429]
    r = cal.get("/healthz")
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
    # another client has its own bucket (behind a local proxy, X-Forwarded-For names the client)
    assert cal.get(path, headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 200
    clock["t"] += 2
    assert cal.get(path).status_code == 200


def test_forwarded_for_is_trusted_only_from_a_local_peer():
    fwd = [(b"x-forwarded-for", b"198.51.100.1, 203.0.113.9")]
    assert calendar_feed.client_ip({"client": ("127.0.0.1", 1), "headers": fwd}) == "203.0.113.9"
    assert calendar_feed.client_ip({"client": ("172.17.0.1", 1), "headers": fwd}) == "203.0.113.9"
    assert calendar_feed.client_ip({"client": ("8.8.8.8", 1), "headers": fwd}) == "8.8.8.8"


def test_bucket_forgets_idle_clients():
    clock = {"t": 0.0}
    b = calendar_feed.TokenBucket(rate=1, burst=2, clock=lambda: clock["t"], max_keys=3)
    for i in range(3):
        b.take(f"10.0.0.{i}")
    clock["t"] = 100
    b.take("10.0.0.9")
    b.take("10.0.0.8")
    assert set(b.buckets) == {"10.0.0.9", "10.0.0.8"}
