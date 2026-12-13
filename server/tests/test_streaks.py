from datetime import timedelta

from bounty import scheduler
from bounty.db import iso, now
from conftest import uid


def habit(owner, **kw):
    return owner.post("/api/tasks", json={"title": "Gym", "points": 10, "penalty": 4, "repeat": "daily",
                                          "due": iso(now() + timedelta(hours=3)), **kw}).json()


def open_one(owner):
    return [t for t in owner.get("/api/tasks?status=open").json()][0]


def test_hits_build_a_streak(owner):
    habit(owner)
    for _ in range(3):
        owner.post(f"/api/tasks/{open_one(owner)['id']}/done")
    [s] = owner.get("/api/streaks").json()
    assert (s["title"], s["repeat"], s["current"], s["best"]) == ("Gym", "daily", 3, 3)
    assert s["recent"] == {"hits": 3, "of": 3} and s["outcomes"] == ["hit"] * 3
    assert s["next"]["taskId"] == open_one(owner)["id"]  # the upcoming one doesn't count either way


def test_a_miss_breaks_the_streak_and_a_late_one_does_too(owner, store):
    habit(owner)
    owner.post(f"/api/tasks/{open_one(owner)['id']}/done")
    owner.post(f"/api/tasks/{open_one(owner)['id']}/done")
    scheduler.tick(store, now() + timedelta(days=5))  # the open one goes overdue: charged, next one made
    [s] = owner.get("/api/streaks").json()
    assert s["outcomes"] == ["hit", "hit", "miss"] and s["current"] == 0 and s["best"] == 2
    assert s["recent"] == {"hits": 2, "of": 3} and s["total"] == {"hits": 2, "of": 3}

    # finishing the missed one later is 'late', not a hit
    missed = [t for t in owner.get("/api/tasks?status=open").json() if t["penalized"]][0]
    owner.post(f"/api/tasks/{missed['id']}/done")
    assert owner.get("/api/streaks").json()[0]["outcomes"] == ["hit", "hit", "late"]


def test_an_old_rejection_is_not_a_hit(owner, partner, store):
    habit(owner)
    t = open_one(owner)
    owner.post(f"/api/tasks/{t['id']}/done")
    store.run("UPDATE tasks SET status = 'rejected' WHERE id = ?", t["id"])  # from before partners replaced reviewers
    owner.post(f"/api/tasks/{open_one(owner)['id']}/done")
    assert partner.get("/api/streaks").json() == []  # the partner's own: none
    assert partner.get("/api/streaks", params={"member": uid(owner)}).status_code == 403
    s = owner.get("/api/streaks").json()[0]
    assert s["outcomes"] == ["rejected", "hit"] and s["current"] == 1 and s["recent"] == {"hits": 1, "of": 2}


def test_last_ten_window_and_best_streak(owner, store):
    habit(owner)
    for _ in range(12):
        owner.post(f"/api/tasks/{open_one(owner)['id']}/done")
    scheduler.tick(store, now() + timedelta(days=30))  # past the open one's due time
    s = owner.get("/api/streaks").json()[0]
    assert s["recent"] == {"hits": 9, "of": 10}  # nine hits and the miss
    assert (s["current"], s["best"], s["total"]) == (0, 12, {"hits": 12, "of": 13})


def test_one_off_tasks_have_no_streak_and_ended_series_are_hidden(owner):
    owner.post("/api/tasks", json={"title": "once", "points": 5})
    assert owner.get("/api/streaks").json() == []
    t = habit(owner, title="Floss")
    owner.post(f"/api/tasks/{t['id']}/done")
    nxt = open_one(owner)
    owner.delete(f"/api/tasks/{nxt['id']}")  # no partner: deleting the upcoming one ends the series
    assert owner.get("/api/streaks").json() == []
    assert owner.get("/api/streaks?ended=true").json()[0]["title"] == "Floss"


def test_needs_login(client):
    assert client.get("/api/streaks").status_code == 401
