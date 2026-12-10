from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from bounty import goals, scheduler
from bounty.db import iso, now
from conftest import member, uid

DENVER = ZoneInfo("America/Denver")


def local_day(offset: int, tz=UTC):
    return (now().astimezone(tz) + timedelta(days=offset)).date()


def finish(owner, store, offset: int, n: int = 1, tz=UTC, project=None, due_offset_h=None, title="t"):
    """n tasks completed at local noon `offset` days from today (only past or today)."""
    at = datetime.combine(local_day(offset, tz), time(12), tzinfo=tz)
    at = min(at, now() - timedelta(minutes=1))
    ids = []
    for i in range(n):
        body = {"title": f"{title}{offset}.{i}", "points": 5, **({"project": project} if project else {})}
        t = owner.post("/api/tasks", json=body).json()
        due = iso(at + timedelta(hours=due_offset_h)) if due_offset_h is not None else None
        store.run("UPDATE tasks SET status = 'approved', done_at = ?, due = ? WHERE id = ?", iso(at), due, t["id"])
        ids.append(t["id"])
    return ids


def test_goal_settings_defaults_validation_and_access(app, owner, partner):
    g = owner.get("/api/goals").json()
    assert g["settings"] | {"vacations": None} == {"daily": 5, "weekly": 25, "daysOff": [], "notify": False,
                                                    "vacations": None, "onVacation": False}
    r = owner.patch("/api/goals", json={"daily": 3, "weekly": 10, "daysOff": ["Sunday", "sat"], "notify": True})
    assert r.status_code == 200 and r.json()["daysOff"] == ["sat", "sun"] and r.json()["daily"] == 3
    for bad in ({"daily": -1}, {"daily": "3"}, {"daysOff": ["funday"]}, {"daysOff": list(goals.WEEKDAYS)},
                {"notify": 1}, {"karma": 1}):
        assert owner.patch("/api/goals", json=bad).status_code == 400, bad
    # pal reviews me: may read my goals, but a PATCH only ever changes pal's own
    assert partner.get("/api/goals", params={"member": uid(owner)}).json()["settings"]["daily"] == 3
    assert partner.patch("/api/goals", json={"daily": 9}).status_code == 200
    assert owner.get("/api/goals").json()["settings"]["daily"] == 3
    stranger = member(app, owner, "sam")
    assert stranger.get("/api/goals", params={"member": uid(owner)}).status_code == 403
    assert stranger.get("/api/insights", params={"member": uid(owner)}).status_code == 403


def test_daily_goal_streak_today_pending_and_longest(owner, store):
    owner.patch("/api/goals", json={"daily": 2, "weekly": 0})
    for d in (-6, -5):
        finish(owner, store, d, 2)
    finish(owner, store, -4, 1)  # missed: breaks
    for d in (-3, -2, -1):
        finish(owner, store, d, 2)
    finish(owner, store, 0, 1)
    g = owner.get("/api/goals").json()["daily"]
    assert (g["goal"], g["done"], g["met"], g["current"], g["longest"]) == (2, 1, False, 3, 3)  # today can't break it
    finish(owner, store, 0, 1)
    g = owner.get("/api/goals").json()
    assert (g["daily"]["met"], g["daily"]["current"], g["daily"]["longest"]) == (True, 4, 4)
    assert [x["done"] for x in g["last7"]] == [2, 2, 1, 2, 2, 2, 2]
    assert g["weekly"] | {"done": 0} == {"goal": 0, "done": 0, "met": False, "current": 0, "longest": 0}
    s = owner.get("/api/summary").json()["goal"]
    assert (s["daily"], s["doneToday"], s["dayOff"]) == (2, 2, False)


def test_days_off_pause_goal_streaks(owner, store):
    owner.patch("/api/goals", json={"daily": 1})
    for d in (-4, -3, -1, 0):
        finish(owner, store, d)
    assert owner.get("/api/goals").json()["daily"]["current"] == 2  # -2 had nothing
    off = goals.WEEKDAYS[local_day(-2).weekday()]
    owner.patch("/api/goals", json={"daysOff": [off]})
    g = owner.get("/api/goals").json()["daily"]
    assert (g["current"], g["longest"]) == (4, 4)  # paused, not broken: -4 -3 -1 0
    # met on a day off: still doesn't extend it
    finish(owner, store, -2)
    assert owner.get("/api/goals").json()["daily"]["current"] == 4

    # a vacation does the same
    owner.patch("/api/goals", json={"daysOff": []})
    store.run("DELETE FROM tasks WHERE title = 't-2.0'")
    assert owner.get("/api/goals").json()["daily"]["current"] == 2
    v = owner.post("/api/goals/vacations", json={"start": local_day(-2).isoformat(), "end": local_day(-2).isoformat(),
                                                  "note": "trip"}).json()
    assert v["note"] == "trip" and owner.get("/api/goals").json()["daily"]["current"] == 4
    assert owner.post("/api/goals/vacations", json={"start": "2026-02-02", "end": "2026-02-01"}).status_code == 400
    assert owner.delete(f"/api/goals/vacations/{v['id']}").status_code == 200
    assert owner.get("/api/goals").json()["daily"]["current"] == 2


def test_vacation_mode_on_and_off(owner):
    g = owner.post("/api/goals/vacations", json={}).json()
    assert g["end"] is None and owner.get("/api/goals").json()["settings"]["onVacation"]
    assert owner.get("/api/summary").json()["goal"]["dayOff"] is True
    r = owner.post("/api/goals/vacations/end").json()
    assert r["ended"] == 1 and not r["onVacation"] and r["vacations"] == []  # it only started today: gone
    owner.post("/api/goals/vacations", json={"start": local_day(-3).isoformat()})
    r = owner.post("/api/goals/vacations/end").json()
    assert r["vacations"][0]["end"] == local_day(-1).isoformat() and not r["onVacation"]


def test_weekly_goal_streak(owner, store):
    owner.patch("/api/goals", json={"daily": 0, "weekly": 3})
    today = local_day(0)
    back = today.weekday()  # days since Monday
    for w in (1, 2):
        finish(owner, store, -back - 7 * w, 3)
    g = owner.get("/api/goals").json()["weekly"]
    assert (g["current"], g["longest"], g["done"]) == (2, 2, 0)
    finish(owner, store, 0, 3)
    g = owner.get("/api/goals").json()["weekly"]
    assert (g["current"], g["met"]) == (3, True)


def test_days_off_pause_habit_streaks_but_not_penalties(owner, store):
    owner.post("/api/tasks", json={"title": "Gym", "points": 10, "penalty": 4, "repeat": "daily",
                                   "due": iso(now() + timedelta(hours=3))})
    opened = lambda: owner.get("/api/tasks?status=open").json()[0]  # noqa: E731
    owner.post(f"/api/tasks/{opened()['id']}/done")
    owner.post(f"/api/tasks/{opened()['id']}/done")
    missed = opened()
    scheduler.tick(store, now() + timedelta(days=5))
    [s] = owner.get("/api/streaks").json()
    assert s["outcomes"] == ["hit", "hit", "miss"] and s["current"] == 0 and s["daysOff"] == 0
    day = datetime.fromisoformat(missed["due"]).astimezone(UTC).weekday()
    owner.patch("/api/goals", json={"daysOff": [goals.WEEKDAYS[day]]})
    [s] = owner.get("/api/streaks").json()
    assert s["outcomes"] == ["hit", "hit"] and s["current"] == 2 and s["daysOff"] == 1
    # the penalty stands
    assert store.one("SELECT COUNT(*) AS n FROM entries WHERE kind = 'penalty' AND task_id = ?", missed["id"])["n"] == 1


def test_productivity(owner, partner, store):
    me = uid(owner)
    finish(owner, store, -1, 2, due_offset_h=1)          # on time
    finish(owner, store, -1, 1, due_offset_h=-1)         # late
    finish(owner, store, 0, 1, project="Work")
    t = owner.post("/api/tasks", json={"title": "gone", "points": 1, "penalty": 1,
                                       "due": iso(now() - timedelta(hours=2))}).json()
    scheduler.tick(store)  # charged: missed
    store.run("INSERT INTO entries (user_id, kind, points, item, at, recorded) VALUES (?, 'spend', -250, 'x', ?, ?)",
              me, iso(now() - timedelta(minutes=5)), iso())
    r = owner.get("/api/insights", params={"days": 7}).json()
    assert len(r["daily"]) == 7 and len(r["weekly"]) == 12 and r["daily"][-1]["date"] == r["today"]
    assert [d["completed"] for d in r["daily"][-2:]] == [3, 1]
    assert r["totals"] | {"earned": 0} == {"completed": 4, "onTime": 3, "late": 1, "missed": 1,
                                           "earned": 0, "spent": 2.5, "penalties": 1}
    assert {p["name"]: p["completed"] for p in r["byProject"]} == {"No project": 3, "Work": 1}
    assert sum(w["completed"] for w in r["weekly"]) == 4
    assert r["goals"]["daily"]["goal"] == 5
    assert t["id"]
    # the reviewer reads the same; their own is empty
    assert partner.get("/api/insights", params={"member": me}).json()["totals"]["completed"] == 4
    assert partner.get("/api/insights").json()["totals"]["completed"] == 0
    assert owner.get("/api/insights", params={"days": 0}).status_code == 400
    assert owner.get("/api/insights", params={"days": 30}).json()["days"] == 30


def test_local_days_follow_the_timezone_across_dst(store):
    expr, args = goals.day_sql("c", DENVER, datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 20, tzinfo=UTC))
    assert "CASE" in expr  # one change (8 March) in the range
    store.run("CREATE TEMP TABLE x (c TEXT)")
    for stored, want in (("2026-03-08T06:30:00+00:00", "2026-03-07"),   # 23:30 MST
                         ("2026-03-09T06:30:00+00:00", "2026-03-09"),   # 00:30 MDT
                         ("2026-03-02T07:00:00+00:00", "2026-03-02")):
        store.run("DELETE FROM x")
        store.run("INSERT INTO x VALUES (?)", stored)
        assert store.one(f"SELECT {expr} AS d FROM x", *args)["d"] == want, stored


def test_project_insights(app, owner, partner, store):
    home = owner.post("/api/projects", json={"name": "Home"}).json()
    sub = owner.post("/api/projects", json={"name": "Garden", "parentId": home["id"]}).json()
    finish(owner, store, -2, 2, project="Home")
    finish(owner, store, 0, 1, project="Garden")
    owner.post("/api/tasks", json={"title": "mow", "points": 1, "project": "Garden"})
    owner.post("/api/tasks", json={"title": "late", "points": 1, "project": "Home", "due": iso(now() - timedelta(hours=1))})
    r = owner.get(f"/api/insights/projects/{home['id']}").json()
    assert (r["open"], r["completed"], r["overdue"], r["progress"]) == (2, 3, 1, 0.6)
    assert r["children"] == [{"id": sub["id"], "name": "Garden", "open": 1, "completed": 1, "overdue": 0, "progress": 0.5}]
    assert len(r["burndown"]) == 28 and r["burndown"][-1]["remaining"] == 2 and r["burndown"][-1]["completed"] == 1
    assert r["burndown"][-3]["completed"] == 2  # (made today in this test, so not "remaining" back then)
    assert sum(w["completed"] for w in r["weekly"]) == 3 and r["activity"][0]["kind"] == "created"
    only = owner.get(f"/api/insights/projects/{home['id']}", params={"subprojects": "false"}).json()
    assert (only["open"], only["completed"], only["children"]) == (1, 2, [])
    assert partner.get(f"/api/insights/projects/{home['id']}").status_code == 200  # pal reviews me
    stranger = member(app, owner, "sam")
    assert stranger.get(f"/api/insights/projects/{home['id']}").status_code == 404
    assert owner.get("/api/insights/projects/9999").status_code == 404


def test_goal_reached_notification_once_a_day(owner, store):
    me = uid(owner)
    owner.patch("/api/goals", json={"daily": 2})
    finish(owner, store, 0, 2)
    scheduler.tick(store)
    assert store.one("SELECT COUNT(*) AS n FROM notifications WHERE user_id = ?", me)["n"] == 0  # off by default
    owner.patch("/api/goals", json={"notify": True})
    scheduler.tick(store)
    scheduler.tick(store)
    rows = store.all("SELECT title FROM notifications WHERE user_id = ?", me)
    assert [r["title"] for r in rows] == ["Daily goal reached"]


def test_export_and_import_goals(app, owner, store):
    owner.patch("/api/goals", json={"daily": 4, "daysOff": ["sun"]})
    owner.post("/api/goals/vacations", json={"start": "2026-07-01", "end": "2026-07-14", "note": "summer"})
    doc = owner.get("/api/export").json()
    assert doc["goals"]["daily"] == 4 and doc["goals"]["vacations"][0]["note"] == "summer"
    sam = member(app, owner, "sam")
    import json
    r = sam.post("/api/import", params={"format": "bounty"}, content=json.dumps(doc))
    assert r.status_code == 200, r.text
    assert r.json()["goals"] == "imported"
    g = sam.get("/api/goals").json()["settings"]
    assert (g["daily"], g["daysOff"], len(g["vacations"])) == (4, ["sun"], 1)
    r = sam.post("/api/import", params={"format": "bounty"}, content=json.dumps(doc)).json()
    assert r["goals"] == "kept" and len(sam.get("/api/goals").json()["settings"]["vacations"]) == 1
