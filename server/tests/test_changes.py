from datetime import timedelta

from bounty import scheduler
from bounty.db import iso, now
from conftest import topic, uid


def mk(owner, store, aged=True, **kw):
    """An exposed task: due tomorrow, 20 points, 10 penalty. `aged` moves it past the 10-minute grace."""
    body = {"title": "Gym", "points": 20, "penalty": 10, "due": iso(now() + timedelta(days=1)), **kw}
    t = owner.post("/api/tasks", json=body).json()
    if aged:
        store.run("UPDATE tasks SET created = ? WHERE id = ?", iso(now() - timedelta(hours=1)), t["id"])
    return t


def test_lowering_the_penalty_waits_for_the_partner(owner, partner, store, ntfy_log):
    topic(partner, "pal-topic")
    t = mk(owner, store)
    r = owner.patch(f"/api/tasks/{t['id']}", json={"penalty": 0, "title": "Gym session"}).json()
    assert r["title"] == "Gym session" and r["penalty"] == 10  # the safe part applied, the penalty didn't
    c = r["change"]
    assert c["status"] == "pending" and c["summary"] == "penalty 10 → 0" and c["payload"] == {"penalty": 0}
    assert any(n["url"].endswith("/pal-topic") and n["title"] == "Change request: Gym" and n["body"] == "penalty 10 → 0"
               for n in ntfy_log)

    assert owner.post(f"/api/changes/{c['id']}/approve").status_code == 403
    assert partner.post(f"/api/changes/{c['id']}/approve", json={"note": "ok"}).json()["status"] == "approved"
    assert owner.get(f"/api/tasks/{t['id']}").json()["penalty"] == 0
    assert partner.post(f"/api/changes/{c['id']}/approve").status_code == 409


def test_denied_change_leaves_the_task_alone(owner, partner, store):
    t = mk(owner, store)
    c = owner.patch(f"/api/tasks/{t['id']}", json={"due": iso(now() + timedelta(days=3))}).json()["change"]
    assert c["summary"].startswith("due ")
    assert partner.post(f"/api/changes/{c['id']}/deny", json={"note": "no"}).json()["status"] == "denied"
    assert owner.get(f"/api/tasks/{t['id']}").json()["due"] == t["due"]


def test_every_way_out_is_covered(owner, partner, store):
    t = mk(owner, store, repeat="daily")
    for patch in ({"penalty": 5}, {"penalty": None, "points": 10}, {"due": None}, {"repeat": None}, {"repeat": "weekly:MO"},
                  {"due": iso(now() + timedelta(days=2))}):
        r = owner.patch(f"/api/tasks/{t['id']}", json=patch).json()
        assert r["change"], patch
    now_t = owner.get(f"/api/tasks/{t['id']}").json()
    assert (now_t["penalty"], now_t["repeat"], now_t["due"]) == (10, "daily", t["due"])
    d = owner.delete(f"/api/tasks/{t['id']}").json()
    assert d["deleted"] is False and d["change"]["kind"] == "delete"
    assert owner.get(f"/api/tasks/{t['id']}").status_code == 200
    assert partner.post(f"/api/changes/{d['change']['id']}/approve").status_code == 200
    assert owner.get(f"/api/tasks/{t['id']}").status_code == 404


def test_making_it_stricter_is_free(owner, partner, store):
    t = mk(owner, store)
    r = owner.patch(f"/api/tasks/{t['id']}", json={"penalty": 15, "points": 5, "due": iso(now() + timedelta(hours=2))}).json()
    assert r["change"] is None and r["penalty"] == 15 and r["points"] == 5


def test_newer_request_replaces_the_older_one(owner, partner, store):
    t = mk(owner, store)
    a = owner.patch(f"/api/tasks/{t['id']}", json={"penalty": 5}).json()["change"]
    b = owner.patch(f"/api/tasks/{t['id']}", json={"penalty": 0}).json()["change"]
    assert [c["id"] for c in owner.get("/api/changes").json()] == [b["id"]]
    assert owner.post(f"/api/changes/{a['id']}/cancel").status_code == 409
    assert owner.post(f"/api/changes/{b['id']}/cancel").json()["status"] == "cancelled"


def test_no_gate_without_a_partner_or_an_exposure_or_in_the_grace_window(owner, store, app):
    t = mk(owner, store)  # no partner yet
    assert owner.patch(f"/api/tasks/{t['id']}", json={"penalty": 0}).json()["change"] is None
    assert owner.delete(f"/api/tasks/{t['id']}").json()["deleted"] is True

    owner.post("/api/users", json={"name": "pal", "password": "partner-pass"})
    fresh = mk(owner, store, aged=False)  # a typo fix right after creating it
    assert owner.patch(f"/api/tasks/{fresh['id']}", json={"penalty": 0}).json()["change"] is None
    no_penalty = mk(owner, store, penalty=0)
    assert owner.delete(f"/api/tasks/{no_penalty['id']}").json()["deleted"] is True
    no_due = owner.post("/api/tasks", json={"title": "x", "points": 5, "penalty": 9}).json()
    store.run("UPDATE tasks SET created = ? WHERE id = ?", iso(now() - timedelta(hours=1)), no_due["id"])
    assert owner.patch(f"/api/tasks/{no_due['id']}", json={"penalty": 0}).json()["change"] is None


def test_partner_made_tasks_and_spawned_repeats_get_no_grace(owner, partner, store):
    t = partner.post("/api/tasks", params={"member": uid(owner)},  # the reviewer adds it to the owner's list
                     json={"title": "Dishes", "points": 10, "penalty": 8,
                           "due": iso(now() + timedelta(days=1)), "repeat": "daily"}).json()
    assert t["userId"] == uid(owner)
    assert owner.patch(f"/api/tasks/{t['id']}", json={"penalty": 0}).json()["change"]  # brand new, but the partner's
    # the partner's own edits are never held
    assert partner.patch(f"/api/tasks/{t['id']}", json={"penalty": 0}).json()["change"] is None
    own = mk(owner, store, aged=False, repeat="daily")
    owner.post(f"/api/tasks/{own['id']}/done")
    spawned = [x for x in owner.get("/api/tasks?status=open").json() if x["series"] == own["id"]][0]
    assert owner.patch(f"/api/tasks/{spawned['id']}", json={"penalty": 0}).json()["change"]


def test_a_charged_penalty_expires_the_request(owner, partner, store):
    t = mk(owner, store)
    c = owner.patch(f"/api/tasks/{t['id']}", json={"penalty": 0}).json()["change"]
    scheduler.tick(store, now() + timedelta(days=2))
    assert owner.get("/api/wallet").json()["balance"] == -10
    assert owner.get("/api/changes?status=expired").json()[0]["id"] == c["id"]
    assert partner.post(f"/api/changes/{c['id']}/approve").status_code == 409
    assert owner.delete(f"/api/tasks/{t['id']}").json()["deleted"] is True  # already charged: nothing left to dodge


def test_partner_cant_be_removed_with_requests_waiting(owner, partner, store):
    t = mk(owner, store)
    owner.patch(f"/api/tasks/{t['id']}", json={"penalty": 0})
    pal = partner.get("/api/me").json()["user"]["id"]
    assert owner.delete(f"/api/users/{pal}").status_code == 409
