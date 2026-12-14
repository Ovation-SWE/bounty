"""P2 of pressure and recovery: last active, welcome back, fresh start, nudges and the weekly plan (comeback.py)."""

from datetime import timedelta

from bounty import comeback, scheduler
from bounty.db import iso, now, parse_time


def _away(store, c, days):
    uid = c.get("/api/me").json()["user"]["id"]
    store.run("UPDATE users SET last_active = ? WHERE id = ?", iso(now() - timedelta(days=days)), uid)
    store.touched = {}
    return uid


def test_writes_count_as_activity_reads_do_not(owner, store):
    uid = owner.get("/api/me").json()["user"]["id"]
    assert store.one("SELECT last_active FROM users WHERE id = ?", uid)["last_active"]  # setup was a write
    _away(store, owner, 5)
    owner.get("/api/summary")
    owner.get("/api/notifications")
    assert owner.get("/api/comeback").json()["daysAway"] == 5
    owner.post("/api/active")
    assert owner.get("/api/comeback").json()["daysAway"] == 0


def test_welcome_back_shows_after_comeback_days_with_a_suggestion(owner, store):
    owner.post("/api/tasks", json={"title": "big", "points": 5, "dread": 5, "firstStep": "outline"})
    owner.post("/api/tasks", json={"title": "easy", "points": 5, "dread": 1, "firstStep": "open the file", "effort": 10})
    owner.post("/api/tasks", json={"title": "late", "points": 5, "due": iso(now() - timedelta(days=2))})
    _away(store, owner, 1)
    assert owner.get("/api/comeback").json()["show"] is False
    _away(store, owner, 3)
    r = owner.get("/api/comeback").json()
    assert r["show"] and r["daysAway"] == 3 and r["overdue"] == 1 and r["open"] == 3
    assert r["suggestion"]["kind"] == "step" and r["suggestion"]["task"]["title"] == "easy"
    assert r["freshStart"]["count"] == 1 and parse_time(r["freshStart"]["to"]) > now()


def test_suggestion_without_any_first_step(owner, store):
    owner.post("/api/tasks", json={"title": "late", "points": 5, "due": iso(now() - timedelta(days=2))})
    r = owner.get("/api/comeback").json()
    assert r["suggestion"]["kind"] == "addStep" and "late" in r["suggestion"]["text"]


def test_fresh_start_moves_overdue_and_is_idempotent(owner, store):
    for i in range(3):
        owner.post("/api/tasks", json={"title": f"t{i}", "points": 5, "due": iso(now() - timedelta(days=i + 1))})
    r = owner.post("/api/comeback/fresh-start", json={"idem_key": "k1"}).json()
    assert (r["moved"], r["waiting"], r["failed"]) == (3, 0, 0)
    assert owner.get("/api/summary").json()["counts"]["overdue"] == 0
    assert owner.post("/api/comeback/fresh-start", json={"idem_key": "k1"}).json()["moved"] == 0
    assert owner.post("/api/comeback/fresh-start", json={}).json()["moved"] == 0


def test_fresh_start_with_a_reviewer_says_what_waits(owner, partner, store):
    me = owner.get("/api/me").json()["user"]["id"]
    partner.put(f"/api/allowance/settings?member={me}", json={"rescueHours": 0})
    owner.post("/api/tasks", json={"title": "charged", "points": 5, "due": iso(now() - timedelta(days=2))})
    t = owner.post("/api/tasks", json={"title": "fresh", "points": 5, "due": iso(now() - timedelta(minutes=1))}).json()
    scheduler.tick(store, now() - timedelta(minutes=30))  # nothing is charged yet: both are open and exposed
    store.run("UPDATE tasks SET created = '2000-01-01T00:00:00+00:00'")
    store.run("UPDATE tasks SET penalized = 1 WHERE title = 'charged'")
    r = owner.post("/api/comeback/fresh-start", json={}).json()
    assert (r["moved"], r["waiting"]) == (1, 1)
    assert [x for x in r["results"] if x["id"] == t["id"]][0]["change"]


def test_nudge_once_per_absence_not_on_days_off(owner, store, ntfy_log):
    owner.post("/api/tasks", json={"title": "thesis", "points": 5, "firstStep": "open the doc"})
    uid = _away(store, owner, 2)
    assert comeback.nudge(store) == 0
    _away(store, owner, 4)
    assert comeback.nudge(store) == 1
    n = owner.get("/api/notifications").json()[0]
    assert n["title"] == "Nothing is on fire" and n["body"].endswith("open the doc")
    assert comeback.nudge(store) == 0  # one per absence
    store.set_user_setting(uid, "lastNudgedFor", None)
    store.set_user_setting(uid, "daysOff", ["mon", "tue", "wed", "thu", "fri", "sat"])
    store.run("INSERT INTO vacations (user_id, start_day, end_day, note, created) VALUES (?, '2000-01-01', NULL, '', ?)",
              uid, iso())
    assert comeback.nudge(store) == 0


def test_at_most_three_nudges_in_a_row(owner, store):
    owner.post("/api/tasks", json={"title": "thesis", "points": 5})
    for i in range(5):
        _away(store, owner, 4 + i)
        comeback.nudge(store)
    uid = owner.get("/api/me").json()["user"]["id"]
    assert store.user_setting(uid, "nudgesInARow") == 3
    assert len(owner.get("/api/notifications").json()) == 3
    owner.put("/api/allowance/settings", json={"nudgeDays": 0})
    _away(store, owner, 20)
    assert comeback.nudge(store) == 0


def test_week_prompt_on_the_review_day_evening(owner, store):
    owner.patch("/api/settings", json={"timezone": "UTC"})
    owner.put("/api/allowance/settings", json={"weeklyReviewDay": "sun"})
    sun_noon, sun_eve = parse_time("2026-12-13T12:00:00Z"), parse_time("2026-12-13T18:30:00Z")
    assert comeback.week_prompt(store, sun_noon) == 0
    assert comeback.week_prompt(store, sun_eve) == 1
    assert comeback.week_prompt(store, sun_eve + timedelta(minutes=5)) == 0
    assert owner.get("/api/notifications").json()[0]["url"] == "/#plan"
    assert comeback.week_prompt(store, parse_time("2027-01-01T19:00:00Z")) == 1  # the first of the month


def test_week_plan_picks_cues_and_moves(owner, store):
    a = owner.post("/api/tasks", json={"title": "a", "points": 5}).json()
    b = owner.post("/api/tasks", json={"title": "b", "points": 5, "due": iso(now() - timedelta(days=3))}).json()
    plan = owner.get("/api/week/plan").json()
    assert plan["overdue"] == 1 and {t["id"] for t in plan["candidates"]} == {a["id"], b["id"]}
    r = owner.post("/api/week/plan", json={"taskIds": [a["id"]], "cues": {str(a["id"]): "after lunch"},
                                            "moveOverdueTo": "monday"}).json()
    assert r["focus"]["taskIds"] == [a["id"]] and r["cues"] == 1 and r["moved"]["moved"] == 1
    assert owner.get(f"/api/tasks/{a['id']}").json()["cue"] == "after lunch"
    assert owner.get("/api/summary").json()["weekFocus"]["taskIds"] == [a["id"]]
    assert owner.post("/api/week/plan", json={"taskIds": [1, 2, 3, 4]}).status_code == 400
