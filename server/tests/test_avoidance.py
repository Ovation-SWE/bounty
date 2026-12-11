"""P4 and P7 of pressure and recovery: cues in reminders, avoidance signals and offers, and "I'm stuck"."""

from datetime import timedelta

from conftest import member, topic

from bounty import scheduler
from bounty.db import iso, now


def _age(store, task_id, days):
    store.run("UPDATE tasks SET created = ? WHERE id = ?", iso(now() - timedelta(days=days)), task_id)


def test_cue_and_first_step_are_in_reminders(owner, store, ntfy_log):
    topic(owner, "me")
    owner.post("/api/tasks", json={"title": "Thesis", "points": 5, "due": iso(now() + timedelta(minutes=30)),
                                   "cue": "after lunch at the desk", "firstStep": "open the doc"})
    scheduler.tick(store)
    assert ntfy_log[0]["body"].endswith("When: after lunch at the desk. Smallest next step: open the doc.")


def test_snoozes_and_postponements_make_a_card(owner, store):
    t = owner.post("/api/tasks", json={"title": "Taxes", "points": 5, "due": iso(now() + timedelta(days=1))}).json()
    rid = owner.post(f"/api/tasks/{t['id']}/reminders", json={"kind": "absolute", "at": iso(now() + timedelta(hours=1))}).json()["id"]
    owner.post(f"/api/reminders/{rid}/snooze", json={"minutes": 10})
    owner.post(f"/api/reminders/{rid}/snooze", json={"minutes": 10})
    assert owner.get("/api/avoidance").json() == []
    owner.patch(f"/api/tasks/{t['id']}", json={"due": iso(now() + timedelta(days=3))})  # postponed
    cards = owner.get("/api/avoidance").json()
    assert [c["task"]["id"] for c in cards] == [t["id"]] and cards[0]["signals"] == ["snoozes"]
    assert "shrink" in cards[0]["offers"] and "start" in cards[0]["offers"] and "askForHelp" not in cards[0]["offers"]
    assert owner.post(f"/api/avoidance/{t['id']}/dismiss").status_code == 200
    assert owner.get("/api/avoidance").json() == []


def test_dread_untouched_for_a_week(owner, store):
    t = owner.post("/api/tasks", json={"title": "Call the bank", "points": 5, "dread": 5, "firstStep": "find the number"}).json()
    assert owner.get("/api/avoidance").json() == []  # new: not untouched for a week
    _age(store, t["id"], 8)
    # its creation was logged "now": read as of 8 days later instead
    from bounty import avoidance
    later = now() + timedelta(days=8)
    assert avoidance.signals(store, 1, later) == {t["id"]: ["dread"]}
    owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 5})
    assert avoidance.signals(store, 1, now() + timedelta(days=6)) == {}


def test_a_repeat_overdue_twice_in_a_row(owner, store):
    owner.put("/api/allowance/settings", json={"rescueHours": 0})
    owner.post("/api/tasks", json={"title": "gym", "points": 5, "due": iso(now() - timedelta(days=2, hours=1)),
                                   "repeat": "daily"})
    scheduler.tick(store)  # round 1 overdue; round 2 made
    store.run("UPDATE tasks SET due = ? WHERE status = 'open' AND spawned = 0", iso(now() - timedelta(hours=1)))
    assert owner.get("/api/avoidance").json() == []
    scheduler.tick(store)  # round 2 overdue too; round 3 made
    cards = owner.get("/api/avoidance").json()
    assert len(cards) == 1 and "slipped" in cards[0]["signals"] and cards[0]["task"]["status"] == "open"


def test_a_reviewer_reads_cards_and_strangers_dont(app, owner, partner, store):
    t = owner.post("/api/tasks", json={"title": "x", "points": 5, "due": iso(now() + timedelta(days=1))}).json()
    for i in range(3):
        owner.patch(f"/api/tasks/{t['id']}", json={"due": iso(now() + timedelta(days=2 + i))})
    me = owner.get("/api/me").json()["user"]["id"]
    store.run("UPDATE tasks SET created = '2000-01-01T00:00:00+00:00'")
    cards = partner.get(f"/api/avoidance?member={me}").json()
    assert cards and "askForHelp" in cards[0]["offers"]
    assert partner.post(f"/api/avoidance/{t['id']}/dismiss").status_code == 403
    assert member(app, owner, "zed").get(f"/api/avoidance?member={me}").status_code == 403


def test_stuck_tells_only_the_reviewer_and_a_comment_answers_it(app, owner, partner, store):
    topic(partner, "pal")
    other = member(app, owner, "zed")
    t = owner.post("/api/tasks", json={"title": "Thesis", "points": 5}).json()
    s = owner.post(f"/api/tasks/{t['id']}/stuck", json={"note": "don't know where to start"}).json()
    assert s["member"] == "me" and s["resolvedAt"] is None
    n = partner.get("/api/notifications").json()[0]
    assert n["title"] == "me is stuck on Thesis" and n["body"].startswith("Not late, just stuck.")
    assert other.get("/api/notifications").json() == []
    assert partner.get("/api/summary").json()["counts"]["stuck"] == 1
    assert [x["id"] for x in partner.get("/api/stuck").json()] == [s["id"]]
    assert other.get("/api/stuck").json() == []
    assert owner.get(f"/api/tasks/{t['id']}").json()["status"] == "open"
    assert owner.get("/api/wallet").json()["balance"] == 0
    partner.post(f"/api/tasks/{t['id']}/comments", json={"body": "start with the outline"})
    assert partner.get("/api/stuck").json() == []
    assert partner.post(f"/api/tasks/{t['id']}/stuck", json={}).status_code == 403
    assert other.post(f"/api/tasks/{t['id']}/stuck", json={}).status_code == 404


def test_stuck_without_a_reviewer(owner):
    t = owner.post("/api/tasks", json={"title": "Thesis", "points": 5}).json()
    assert owner.post(f"/api/tasks/{t['id']}/stuck", json={}).status_code == 409
