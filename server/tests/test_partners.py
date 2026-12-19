"""Accountability partners, failures and contacts.

A partner has no powers: they hear about the member's failures (missed tasks), except tasks labelled private, and
the failures on tasks they gave come first. Only members you added (and your partner) can offer you tasks.

Cast: "me" (the admin), "pal" (my partner: the `partner` fixture), "bob" and "carol" (bob's partner).
"""

import sqlite3
from datetime import timedelta

import pytest

from bounty import scheduler
from bounty.db import iso, now
from conftest import contact, login, member, topic, uid


def late(c, title, points=10, **kw):
    """A task three hours overdue: past the default two-hour rescue window."""
    r = c.post("/api/tasks", json={"title": title, "points": points, "due": iso(now() - timedelta(hours=3)), **kw})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def bob(app, owner):
    return member(app, owner, "bob")


@pytest.fixture
def carol(app, owner, bob):
    c = member(app, owner, "carol")
    assert bob.put("/api/partner", json={"partner": "carol"}).json()["partnerPending"]["name"] == "carol"
    assert c.post("/api/partner/requests/bob/accept").json()["partnerOf"] == [{"id": uid(bob), "name": "bob"}]
    return c


def test_choosing_changing_and_dropping_a_partner(owner, bob, app, ntfy_log):
    assert bob.put("/api/partner", json={"partner": "bob"}).status_code == 400
    assert bob.put("/api/partner", json={"partner": "nobody"}).status_code == 404
    topic(owner, "me-topic")
    carol = member(app, owner, "carol")
    topic(carol, "carol-topic")
    me = bob.put("/api/partner", json={"partner": uid(owner)}).json()
    # a request until they accept: no partner yet, and they hear nothing about bob's tasks
    assert me["partner"] is None and me["hasPartner"] is False
    assert me["partnerPending"] == {"id": uid(owner), "name": "me"}
    assert [r["name"] for r in owner.get("/api/me").json()["partnerRequests"]] == ["bob"]
    assert owner.get("/api/me").json()["partnerOf"] == []
    me = owner.post("/api/partner/requests/bob/accept").json()
    assert me["partnerOf"] == [{"id": uid(bob), "name": "bob"}] and me["partnerRequests"] == []
    me = bob.get("/api/me").json()
    assert me["partner"] == {"id": uid(owner), "name": "me"} and me["hasPartner"] is True
    assert owner.post("/api/partner/requests/bob/accept").status_code == 404  # nothing to answer now
    # changing tells both; nothing has to be settled first
    late(bob, "anything")
    bob.put("/api/partner", json={"partner": "carol"})
    titles = [(n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log]
    assert ("me-topic", "bob asked you to be their accountability partner") in titles
    assert ("me-topic", "bob has a new accountability partner") in titles
    assert ("carol-topic", "bob asked you to be their accountability partner") in titles
    assert ("bob-topic" not in [t for t, _ in titles])
    carol.post("/api/partner/requests/bob/accept")
    assert bob.delete("/api/partner").json()["partner"] is None
    assert ("carol-topic", "bob stopped sharing with you") in [(n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log]
    # one person can be the partner of several members
    eve = member(app, owner, "eve", partner="me")
    bob.put("/api/partner", json={"partner": "me"})
    owner.post("/api/partner/requests/bob/accept")
    assert [m["name"] for m in owner.get("/api/me").json()["partnerOf"]] == ["bob", "eve"]
    assert eve.get("/api/me").json()["partner"]["name"] == "me"


def test_the_old_add_partner_call_asks_the_new_member(owner, app):
    r = owner.post("/api/users", json={"name": "pal", "password": "partner-pass"}).json()
    assert r["role"] == "member"
    assert owner.get("/api/me").json()["partnerPending"] == {"id": r["id"], "name": "pal"}
    pal = login(app, "pal", "partner-pass")
    pal.post("/api/partner/requests/me/accept")
    assert owner.get("/api/me").json()["partner"] == {"id": r["id"], "name": "pal"}
    assert owner.post("/api/users", json={"name": "pal2", "password": "partner-pass"}).status_code == 409


def test_a_missed_task_is_a_failure_the_partner_hears_about(owner, bob, carol, store, ntfy_log):
    topic(carol, "carol-topic")
    t = late(bob, "Gym", 20, penalty=8)
    assert scheduler.tick(store)["penalized"] == 1
    assert scheduler.tick(store)["penalized"] == 0  # once
    [f] = bob.get("/api/failures").json()
    assert (f["taskId"], f["title"], f["penalty"], f["private"], f["outcome"]) == (t["id"], "Gym", 8, False, "open")
    assert [n["title"] for n in ntfy_log if n["url"].endswith("carol-topic")] == ["bob missed: Gym"]
    feed = carol.get("/api/partner/failures").json()
    assert [m["name"] for m in feed["members"]] == ["bob"] and feed["new"] == 1
    assert [x["title"] for x in feed["members"][0]["failures"]] == ["Gym"]
    assert carol.get("/api/summary").json()["counts"]["partnerNew"] == 1
    assert carol.get("/api/summary").json()["counts"]["needsYou"] == 1
    assert carol.post("/api/partner/failures/seen").json()["new"] == 0
    assert carol.get("/api/summary").json()["counts"]["partnerNew"] == 0
    # doing it late shows as done late; the failure stays
    bob.post(f"/api/tasks/{t['id']}/done")
    assert carol.get("/api/partner/failures").json()["members"][0]["failures"][0]["outcome"] == "doneLate"
    # nobody else hears or sees anything
    assert owner.get("/api/partner/failures").json() == {"members": [], "new": 0, "seen": 0}
    assert owner.get("/api/failures").json() == []


def test_private_tasks_stay_private(bob, carol, store, ntfy_log):
    topic(carol, "carol-topic")
    late(bob, "Therapy homework", labels=["Private"])
    late(bob, "Dishes")
    scheduler.tick(store)
    assert [(f["title"], f["private"]) for f in bob.get("/api/failures").json()] == [("Dishes", False),
                                                                                     ("Therapy homework", True)]
    assert [f["title"] for f in carol.get("/api/partner/failures").json()["members"][0]["failures"]] == ["Dishes"]
    assert [n["title"] for n in ntfy_log if n["url"].endswith("carol-topic")] == ["bob missed: Dishes"]
    assert carol.get("/api/summary").json()["counts"]["partnerNew"] == 1
    # labelling it private afterwards doesn't hide a failure already recorded
    d = next(f for f in bob.get("/api/failures").json() if f["title"] == "Dishes")
    bob.patch(f"/api/tasks/{d['taskId']}", json={"labels": ["private"]})
    assert [f["title"] for f in carol.get("/api/partner/failures").json()["members"][0]["failures"]] == ["Dishes"]


def test_tasks_the_partner_gave_come_first(owner, bob, carol, store):
    contact(bob, "me")
    for who, title in ((carol, "Carol's"), (owner, "Mine")):
        o = who.post("/api/offers", json={"title": title, "points": 5, "to": "bob",
                                          "due": iso(now() + timedelta(days=1))}).json()
        assert bob.post(f"/api/offers/{o['id']}/accept").status_code == 200
    late(bob, "Own")
    store.run("UPDATE tasks SET due = ? WHERE user_id = ? AND status = 'open'", iso(now() - timedelta(hours=3)), uid(bob))
    scheduler.tick(store)
    fs = carol.get("/api/partner/failures").json()["members"][0]["failures"]
    assert fs[0]["title"] == "Carol's" and fs[0]["givenBy"] == uid(carol)
    assert {f["title"] for f in fs[1:]} == {"Mine", "Own"}
    assert next(f for f in fs if f["title"] == "Mine")["givenName"] == "me"


def test_failures_are_append_only(bob, store):
    late(bob, "x")
    scheduler.tick(store)
    for sql in ("UPDATE failures SET private = 1", "DELETE FROM failures"):
        with pytest.raises(sqlite3.IntegrityError):
            store.run(sql)
    # deleting the task leaves the failure, marked gone
    t = bob.get("/api/failures").json()[0]
    assert bob.delete(f"/api/tasks/{t['taskId']}").json()["deleted"] is True
    assert bob.get("/api/failures").json()[0]["outcome"] == "gone"


def test_only_contacts_and_the_partner_can_offer(owner, bob, carol, app):
    b = uid(bob)
    # bob hasn't added me: no offers from me, but carol (his partner) may
    r = owner.post("/api/offers", json={"title": "Dishes", "points": 5, "to": "bob"})
    assert r.status_code == 403 and "hasn't added you" in r.json()["detail"]
    assert carol.post("/api/offers", json={"title": "Laundry", "points": 8, "to": b}).status_code == 200
    assert next(m for m in owner.get("/api/members").json() if m["name"] == "bob")["canOffer"] is False
    contact(bob, "me")
    assert next(m for m in owner.get("/api/members").json() if m["name"] == "bob")["canOffer"] is True
    assert next(m for m in bob.get("/api/members").json() if m["name"] == "me")["isContact"] is True
    assert [c["name"] for c in bob.get("/api/contacts").json()] == ["me"]
    # adding is one-way
    assert bob.post("/api/offers", json={"title": "x", "points": 1, "to": "me"}).status_code == 403
    # any sender may suggest a penalty; the recipient sees it and can change it when accepting
    o = owner.post("/api/offers", json={"title": "Dishes", "points": 5, "penalty": 2, "to": "bob"}).json()
    assert o["penalty"] == 2
    t = bob.post(f"/api/offers/{o['id']}/accept", json={"penalty": 1}).json()["task"]
    assert (t["userId"], t["penalty"], t["offeredBy"]) == (b, 1, "me")
    assert bob.post("/api/offers", json={"title": "x", "points": 1}).status_code == 400  # say who it's for
    assert bob.post("/api/contacts", json={"member": "bob"}).status_code == 400
    assert bob.delete("/api/contacts/me").json() == []
    assert owner.post("/api/offers", json={"title": "Again", "points": 5, "to": "bob"}).status_code == 403
    # an invite link is still for anyone, never with a penalty
    inv = bob.post("/api/invites", json={"label": "Sam"}).json()["token"]
    guest = login(app, "me", "owner-pass")
    assert guest.post(f"/api/inbox/{inv}", json={"name": "Sam", "title": "Mow", "points": 3, "penalty": 1}).status_code == 403
    assert guest.post(f"/api/inbox/{inv}", json={"name": "Sam", "title": "Mow", "points": 3}).status_code == 200


def test_stuck_tells_the_partner_and_the_member_resolves_it(bob, carol, ntfy_log):
    topic(carol, "carol-topic")
    t = bob.post("/api/tasks", json={"title": "Taxes", "points": 30}).json()
    s = bob.post(f"/api/tasks/{t['id']}/stuck", json={"note": "the form"}).json()
    assert [n["title"] for n in ntfy_log if n["url"].endswith("carol-topic")] == ["bob is stuck on Taxes"]
    assert carol.get("/api/stuck").json() == []  # a word, not access
    assert carol.post(f"/api/stuck/{s['id']}/resolve").status_code == 404
    assert bob.post(f"/api/stuck/{s['id']}/resolve").json()["resolvedAt"]
    bob.delete("/api/partner")
    assert bob.post(f"/api/tasks/{t['id']}/stuck").status_code == 409
