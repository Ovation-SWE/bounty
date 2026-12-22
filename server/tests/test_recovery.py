"""P1 of pressure and recovery: soft overdue notices, the re-plan flow and the rescue window (recovery.py)."""

from datetime import timedelta

from conftest import member, topic

from bounty import recovery, scheduler
from bounty.db import iso, now, parse_time


def _old(store, task_id):
    """An old task: made long ago."""
    store.run("UPDATE tasks SET created = '2000-01-01T00:00:00+00:00' WHERE id = ?", task_id)


def test_settings_defaults_and_validation(owner):
    s = owner.get("/api/allowance/settings").json()
    assert s["softFail"] is True and s["rescueHours"] == 2 and s["allowanceMode"] is False and s["gateOnDebt"] is False
    s = owner.put("/api/allowance/settings", json={"comebackDays": 4, "workWindow": "9:00-17:30"}).json()
    assert s["comebackDays"] == 4 and s["workWindow"] == "09:00-17:30"
    assert owner.put("/api/allowance/settings", json={"nope": 1}).status_code == 400
    assert owner.put("/api/allowance/settings", json={"rescueHours": -1}).status_code == 400
    assert owner.put("/api/allowance/settings", json={"allowanceFloorMin": 500}).status_code == 400
    assert owner.put("/api/allowance/settings", json={"comebackDays": None}).json()["comebackDays"] == 2


def test_rescue_hours_are_the_members_own(owner, partner):
    me = owner.get("/api/me").json()["user"]["id"]
    assert owner.put("/api/allowance/settings", json={"rescueHours": 6}).json()["rescueHours"] == 6
    assert partner.put(f"/api/allowance/settings?member={me}", json={"rescueHours": 0}).status_code == 403
    assert partner.get(f"/api/allowance/settings?member={me}").status_code == 403
    assert owner.get("/api/allowance/settings").json()["rescueHours"] == 6


def test_landmarks_are_in_the_future_and_local():
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Berlin")
    tue_noon = parse_time("2026-12-08T11:00:00Z")
    got = {m["key"]: parse_time(m["at"]).astimezone(tz) for m in recovery.landmarks(tz, tue_noon)}
    assert got["evening"].hour == 19 and got["evening"].day == 8
    assert (got["tomorrow"].day, got["tomorrow"].hour) == (9, 9)
    assert got["weekend"].weekday() == 5 and got["weekend"].day == 12
    assert got["monday"].weekday() == 0 and got["monday"].day == 14
    assert (got["month"].month, got["month"].day) == (1, 1)
    late_sat = parse_time("2026-12-12T20:00:00Z")
    got = {m["key"]: m for m in recovery.landmarks(tz, late_sat)}
    assert "evening" not in got and parse_time(got["weekend"]["at"]).astimezone(tz).day == 19


def test_rescue_window_delays_the_penalty_with_one_soft_notice(owner, store, ntfy_log):
    topic(owner, "me")
    t = owner.post("/api/tasks", json={"title": "Call mum", "points": 20, "due": iso(now() - timedelta(minutes=30))}).json()
    assert scheduler.tick(store)["penalized"] == 0
    scheduler.tick(store)
    n = owner.get("/api/notifications").json()
    assert len(n) == 1 and n[0]["title"] == "Overdue: Call mum" and "no penalty" in n[0]["body"]
    assert n[0]["actions"] == ["replan"] and n[0]["task"] == t["id"]
    later = now() + timedelta(hours=2)
    assert scheduler.tick(store, later)["penalized"] == 1
    assert owner.get("/api/wallet").json()["balance"] == -10
    body = owner.get("/api/notifications").json()[0]["body"]
    assert body == "-10 points. It happens. Pick a new time, or make it smaller."


def test_soft_fail_off_and_no_rescue_is_the_old_notice(owner, store):
    owner.put("/api/allowance/settings", json={"softFail": False, "rescueHours": 0})
    owner.post("/api/tasks", json={"title": "x", "points": 20, "due": iso(now() - timedelta(minutes=1))})
    assert scheduler.tick(store)["penalized"] == 1
    n = owner.get("/api/notifications").json()[0]
    assert (n["title"], n["body"], n["url"]) == ("Overdue: x", "-10 points", "/") and "actions" not in n


def test_penalty_can_be_left_out_of_the_notice(owner, store):
    owner.put("/api/allowance/settings", json={"showPenaltyInNotice": False, "rescueHours": 0})
    owner.post("/api/tasks", json={"title": "x", "points": 20, "due": iso(now() - timedelta(minutes=1))})
    scheduler.tick(store)
    assert "points" not in owner.get("/api/notifications").json()[0]["body"]


def test_replan_in_the_rescue_window_is_no_failure(owner, partner, store):
    t = owner.post("/api/tasks", json={"title": "x", "points": 20, "due": iso(now() - timedelta(minutes=30))}).json()
    _old(store, t["id"])
    opts = owner.get(f"/api/tasks/{t['id']}/replan").json()
    assert opts["rescue"] is True and opts["landmarks"]
    r = owner.post(f"/api/tasks/{t['id']}/replan", json={"landmark": "tomorrow", "firstStep": "open it",
                                                         "cue": "after coffee"}).json()
    assert r["task"]["due"] == r["due"] and r["task"]["firstStep"] == "open it"
    assert not r["task"]["overdue"]
    assert scheduler.tick(store, now() + timedelta(hours=3))["penalized"] == 0
    kinds = [a["kind"] for a in owner.get(f"/api/tasks/{t['id']}/activity").json()]
    assert "replanned" in kinds
    assert owner.get("/api/failures").json() == []  # saved in time: the partner hears nothing


def test_replan_after_the_window_moves_it_at_once(owner, store):
    owner.put("/api/allowance/settings", json={"rescueHours": 0})
    t = owner.post("/api/tasks", json={"title": "x", "points": 20, "due": iso(now() + timedelta(hours=1))}).json()
    _old(store, t["id"])
    r = owner.post(f"/api/tasks/{t['id']}/replan", json={"landmark": "monday", "firstStep": "a"}).json()
    assert r["task"]["firstStep"] == "a" and r["task"]["due"] == r["due"] != t["due"] and "change" not in r


def test_replan_refuses_the_past_and_other_members(app, owner, partner):
    t = owner.post("/api/tasks", json={"title": "x", "points": 20}).json()
    assert owner.post(f"/api/tasks/{t['id']}/replan", json={"due": iso(now() - timedelta(hours=1))}).status_code == 400
    assert owner.post(f"/api/tasks/{t['id']}/replan", json={"landmark": "never"}).status_code == 400
    assert owner.post(f"/api/tasks/{t['id']}/replan", json={}).status_code == 400
    assert partner.post(f"/api/tasks/{t['id']}/replan", json={"landmark": "tomorrow"}).status_code == 404
    stranger = member(app, owner, "zed")
    assert stranger.post(f"/api/tasks/{t['id']}/replan", json={"landmark": "tomorrow"}).status_code == 404


def test_rescue_spawns_the_next_repeat_at_the_end_of_the_window(owner, store):
    t = owner.post("/api/tasks", json={"title": "gym", "points": 5, "due": iso(now() - timedelta(minutes=10)),
                                       "repeat": "daily"}).json()
    scheduler.tick(store)
    assert len([x for x in owner.get("/api/tasks").json() if x["title"] == "gym"]) == 1
    scheduler.tick(store, now() + timedelta(hours=2))
    assert len([x for x in owner.get("/api/tasks").json() if x["title"] == "gym"]) == 2
    assert t


def test_deleting_an_overdue_task_is_a_failure(owner, partner, store):
    """Deleting is no way round the partner: an open task past its due time fails as it goes."""
    t = owner.post("/api/tasks", json={"title": "x", "points": 20, "due": iso(now() - timedelta(minutes=30))}).json()
    u = owner.post("/api/tasks", json={"title": "y", "points": 20, "due": iso(now() + timedelta(hours=3))}).json()
    owner.delete(f"/api/tasks/{t['id']}")
    owner.delete(f"/api/tasks/{u['id']}")
    assert [(f["title"], f["outcome"]) for f in owner.get("/api/failures").json()] == [("x", "gone")]
    assert [f["title"] for f in partner.get("/api/partner/failures").json()["members"][0]["failures"]] == ["x"]


def test_presets_set_the_recovery_keys_in_one_go(owner, partner):
    r = owner.get("/api/allowance/presets").json()
    assert r["current"] == "standard" and [p["name"] for p in r["presets"]] == ["gentle", "standard", "firm"]
    r = owner.put("/api/allowance/presets", json={"name": "gentle"}).json()
    assert r["current"] == "gentle"
    s = owner.get("/api/allowance/settings").json()
    assert s["rescueHours"] == 12 and s["showPenaltyInNotice"] is False and s["allowanceMode"] is False  # allowance untouched
    assert partner.get("/api/allowance/presets").json()["current"] == "standard"  # each member's own
    owner.put("/api/allowance/settings", json={"rescueHours": 5})
    assert owner.get("/api/allowance/presets").json()["current"] is None  # changed by hand
    assert owner.put("/api/allowance/presets", json={"name": "firm"}).json()["current"] == "firm"
    assert owner.get("/api/allowance/settings").json()["rescueHours"] == 0
    assert owner.put("/api/allowance/presets", json={"name": "brutal"}).status_code == 400
