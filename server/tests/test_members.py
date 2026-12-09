"""Members with separate wallets, and reviewers who see only the members they review.

Cast: "me" (the admin), "pal" (reviews me: the `partner` fixture), "bob" (a member) and "carol" (reviews bob).
"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from bounty import scheduler
from bounty.db import iso, now
from conftest import login, member, pair_app, topic, uid


def balance(c, **params):
    return c.get("/api/wallet", params=params).json()["balance"]


def earn(c, title="x", points=10, **kw):
    t = c.post("/api/tasks", json={"title": title, "points": points, **kw}).json()
    assert c.post(f"/api/tasks/{t['id']}/done").status_code == 200
    return t


@pytest.fixture
def bob(app, owner):
    return member(app, owner, "bob")


@pytest.fixture
def carol(app, owner, bob):
    c = member(app, owner, "carol")
    assert bob.put("/api/reviewer", json={"reviewer": "carol"}).json()["reviewer"]["name"] == "carol"
    return c


def test_the_admin_manages_members(owner, bob, app):
    assert owner.get("/api/me").json()["isAdmin"] is True and bob.get("/api/me").json()["isAdmin"] is False
    assert bob.post("/api/members", json={"name": "eve", "password": "eve-pass-1"}).status_code == 403
    assert owner.post("/api/members", json={"name": "Bob", "password": "whatever1"}).status_code == 400  # names are unique
    assert [(m["name"], m["role"]) for m in bob.get("/api/members").json()] == [("me", "admin"), ("bob", "member")]

    dan = member(app, owner, "dan")
    assert bob.delete(f"/api/members/{uid(dan)}").status_code == 403
    assert owner.delete(f"/api/members/{uid(owner)}").status_code == 409  # not the admin
    earn(bob)
    assert owner.delete(f"/api/members/{uid(bob)}").status_code == 409  # bob has points history: the ledger stays
    dan_id = uid(dan)
    assert owner.delete(f"/api/members/{dan_id}").status_code == 200
    assert dan.get("/api/me").status_code == 401  # the session went with the account
    assert [m["name"] for m in owner.get("/api/members").json()] == ["me", "bob"]


def test_wallets_and_lists_are_separate(owner, bob):
    earn(owner, "mine", 30)
    t = earn(bob, "bobs", 7)
    assert balance(owner) == 30 and balance(bob) == 7
    assert [e["points"] for e in bob.get("/api/ledger").json()] == [7]
    assert [x["title"] for x in owner.get("/api/tasks").json()] == ["mine"]
    assert owner.get("/api/facets").json() == bob.get("/api/facets").json() == {"projects": [], "tags": []}

    # bob can't read or change any of mine, by id or with ?member=
    me, mine = uid(owner), owner.post("/api/tasks", json={"title": "secret", "points": 5}).json()
    assert bob.get(f"/api/tasks/{mine['id']}").status_code == 404
    assert bob.patch(f"/api/tasks/{mine['id']}", json={"title": "x"}).status_code == 404
    assert bob.delete(f"/api/tasks/{mine['id']}").status_code == 404
    assert bob.post(f"/api/tasks/{mine['id']}/done").status_code == 404
    for path in ("/api/tasks", "/api/wallet", "/api/ledger", "/api/summary", "/api/streaks", "/api/facets",
                 "/api/changes", "/api/offers", "/api/capture", "/api/apps"):
        assert bob.get(path, params={"member": me}).status_code == 403, path
    assert bob.post("/api/tasks", params={"member": me}, json={"title": "x", "points": 1}).status_code == 403
    assert bob.post("/api/ledger/adjust", params={"member": me}, json={"points": 99, "note": "gift"}).status_code == 403
    assert owner.post(f"/api/tasks/{t['id']}/undo").status_code == 404  # nor I bob's
    # without a reviewer, a member adjusts their own points
    assert bob.post("/api/ledger/adjust", json={"points": -2, "note": "oops"}).json()["balance"] == 5
    assert balance(owner) == 30

    # inbox, invites and apps are each member's own
    item = owner.post("/api/capture", json={"text": "call mum"}).json()
    assert bob.get("/api/capture").json() == []
    assert bob.post(f"/api/capture/{item['id']}/file", json={"points": 1}).status_code == 404
    inv = owner.post("/api/invites", json={"label": "Sam"}).json()
    assert bob.get("/api/invites").json() == [] and bob.delete(f"/api/invites/{inv['id']}").status_code == 404


def test_an_app_token_reaches_only_its_members_wallet(owner, bob, client):
    earn(owner, "mine", 30)
    earn(bob, "bobs", 7)
    mine, bobs = pair_app(owner, client, "Narrate"), pair_app(bob, client, "Reader")
    h = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731
    assert client.get("/api/v1/wallet", headers=h(mine)).json()["balance"] == 30
    assert client.get("/api/v1/wallet", headers=h(bobs)).json()["balance"] == 7
    assert set(client.get("/api/v1/me", headers=h(bobs)).json()) == {"id", "name"}  # the shape didn't change
    r = client.post("/api/v1/spend", headers=h(bobs), json={"spends": [{"points": 10, "idem_key": "k1"}]}).json()
    assert r["balance"] == -3 and r["canSpend"] is False and r["recorded"] == 1
    # the same key from another app is another spend; nothing reached my wallet
    client.post("/api/v1/spend", headers=h(mine), json={"spends": [{"points": 1, "idem_key": "k1"}]})
    assert balance(owner) == 29 and balance(bob) == -3
    assert [a["name"] for a in owner.get("/api/apps").json()["apps"]] == ["Narrate"]
    reader = bob.get("/api/apps").json()["apps"][0]
    assert reader["spent"] == 10
    assert owner.delete(f"/api/apps/{reader['id']}").status_code == 404  # only bob revokes bob's app
    assert client.get("/api/v1/wallet", headers=h(bobs)).status_code == 200


def test_token_lanes_still_hold(owner, bob, client):
    usr = client.post("/api/login", json={"name": "bob", "password": "bob-pass-1"}).json()["token"]
    app_token = pair_app(bob, client)
    inv = bob.post("/api/invites", json={"label": "Sam"}).json()["token"]
    fresh = TestClient(client.app)
    for path in ("/api/v1/wallet", "/api/v1/me"):
        assert fresh.get(path, headers={"Authorization": f"Bearer {usr}"}).status_code == 401
        assert fresh.get(path, headers={"Authorization": f"Bearer {inv}"}).status_code == 401
    for path in ("/api/members", "/api/me", "/api/review", "/api/tasks"):
        assert fresh.get(path, headers={"Authorization": f"Bearer {app_token}"}).status_code == 403
        assert fresh.get(path, headers={"Authorization": f"Bearer {inv}"}).status_code == 401
    assert fresh.put("/api/reviewer", json={"reviewer": "me"}, headers={"Authorization": f"Bearer {inv}"}).status_code == 401
    assert fresh.get(f"/api/inbox/{inv}").json() == {"label": "Sam", "owner": "bob"}


def test_a_reviewer_reviews_only_their_members(owner, partner, bob, carol, ntfy_log):
    topic(carol, "carol-topic")
    topic(partner, "pal-topic")
    me, b = uid(owner), uid(bob)
    assert carol.get("/api/me").json()["reviewees"] == [{"id": b, "name": "bob"}]
    assert partner.get("/api/me").json()["reviewees"] == [{"id": me, "name": "me"}]
    assert bob.get("/api/me").json()["hasPartner"] is True and bob.get("/api/me").json()["reviewer"]["name"] == "carol"

    bt = earn(bob, "bob's chore", 12)
    mt = earn(owner, "my chore", 20)
    assert [n["url"].rsplit("/", 1)[1] for n in ntfy_log if n["title"].startswith("Review:")] == ["carol-topic", "pal-topic"]
    assert [t["id"] for t in carol.get("/api/review").json()["tasks"]] == [bt["id"]]
    assert [t["id"] for t in partner.get("/api/review").json()["tasks"]] == [mt["id"]]
    assert carol.get("/api/summary").json()["counts"]["toReview"] == 1

    # carol reads bob's lists and wallet, but nobody else's
    assert [t["title"] for t in carol.get("/api/tasks", params={"member": b}).json()] == ["bob's chore"]
    assert balance(carol, member=b) == 12 and balance(carol) == 0
    assert carol.get("/api/tasks", params={"member": me}).status_code == 403
    assert carol.get(f"/api/tasks/{mt['id']}").status_code == 404
    assert carol.post(f"/api/tasks/{mt['id']}/approve").status_code == 404
    assert partner.post(f"/api/tasks/{bt['id']}/reject").status_code == 404
    # ...and acts on bob's wallet only
    r = carol.post(f"/api/tasks/{bt['id']}/reject", json={"note": "not done"}).json()
    assert r["task"]["status"] == "rejected" and r["wallet"]["balance"] == 0 and balance(owner) == 20
    assert bob.post(f"/api/tasks/{bt['id']}/approve").status_code == 403  # nobody reviews their own
    assert carol.post("/api/ledger/adjust", params={"member": b}, json={"points": 3, "note": "bonus"}).json()["balance"] == 3
    assert bob.post("/api/ledger/adjust", json={"points": 50, "note": "me"}).status_code == 403  # carol does that
    assert balance(owner) == 20


def test_change_requests_go_to_the_members_reviewer(owner, partner, bob, carol, store):
    t = bob.post("/api/tasks", json={"title": "Gym", "points": 20, "penalty": 10,
                                     "due": iso(now() + timedelta(days=1))}).json()
    store.run("UPDATE tasks SET created = ? WHERE id = ?", iso(now() - timedelta(hours=1)), t["id"])
    c = bob.patch(f"/api/tasks/{t['id']}", json={"penalty": 0}).json()["change"]
    assert c["userId"] == uid(bob)
    assert [x["id"] for x in carol.get("/api/review").json()["changes"]] == [c["id"]]
    assert partner.get("/api/review").json()["changes"] == []
    assert partner.post(f"/api/changes/{c['id']}/approve").status_code == 404
    assert owner.post(f"/api/changes/{c['id']}/cancel").status_code == 404
    # carol can't be dropped while it waits, then can
    assert bob.delete("/api/reviewer").status_code == 409
    assert carol.post(f"/api/changes/{c['id']}/approve").json()["status"] == "approved"
    assert bob.get(f"/api/tasks/{t['id']}").json()["penalty"] == 0
    assert bob.delete("/api/reviewer").json()["reviewer"] is None
    # no reviewer: bob's edits apply at once, and his check-offs are approved straight away
    assert bob.patch(f"/api/tasks/{t['id']}", json={"due": None}).json()["change"] is None
    assert bob.post(f"/api/tasks/{t['id']}/done").json()["task"]["status"] == "approved"


def test_offers_between_members(owner, partner, bob, carol):
    b = uid(bob)
    # anyone can offer bob a task; only carol, his reviewer, can attach a penalty
    assert owner.post("/api/offers", json={"title": "Dishes", "points": 5, "to": "bob", "penalty": 2}).status_code == 403
    assert partner.post("/api/offers", json={"title": "Dishes", "points": 5, "to": b, "penalty": 2}).status_code == 403
    mine = owner.post("/api/offers", json={"title": "Dishes", "points": 5, "to": "bob"}).json()
    hers = carol.post("/api/offers", json={"title": "Laundry", "points": 8, "penalty": 4}).json()  # `to` her one reviewee
    assert (hers["toUserId"], hers["penalty"]) == (b, 4)
    assert {o["title"] for o in bob.get("/api/offers").json()} == {"Dishes", "Laundry"}
    assert [o["title"] for o in owner.get("/api/offers").json()] == ["Dishes"]  # the one I sent
    assert partner.get("/api/offers").json() == []
    assert carol.get("/api/offers", params={"member": b}).status_code == 200
    assert owner.post(f"/api/offers/{hers['id']}/accept").status_code == 404
    assert carol.post(f"/api/offers/{hers['id']}/accept").status_code == 403  # only bob decides
    t = bob.post(f"/api/offers/{hers['id']}/accept").json()["task"]
    assert (t["userId"], t["penalty"], t["offeredBy"]) == (b, 4, "carol")
    assert bob.post(f"/api/offers/{mine['id']}/decline").json()["status"] == "declined"
    assert owner.get("/api/tasks").json() == []

    # an invite link offers to the member who made it
    inv = bob.post("/api/invites", json={"label": "Sam"}).json()["token"]
    o = TestClient(owner.app).post(f"/api/inbox/{inv}", json={"name": "Sam", "title": "Mow", "points": 3}).json()
    assert o["toUserId"] == b and owner.get(f"/api/offers?status=pending").json() == []


def test_a_reviewer_can_add_to_their_members_list(owner, bob, carol, partner):
    b = uid(bob)
    t = carol.post("/api/tasks", params={"member": b}, json={"title": "Bins", "points": 4}).json()
    assert t["userId"] == b and [x["title"] for x in bob.get("/api/tasks").json()] == ["Bins"]
    assert partner.post("/api/tasks", params={"member": b}, json={"title": "x", "points": 1}).status_code == 403


def test_reviewer_links(owner, bob, app):
    assert bob.put("/api/reviewer", json={"reviewer": "bob"}).status_code == 400
    assert bob.put("/api/reviewer", json={"reviewer": "nobody"}).status_code == 404
    assert bob.put("/api/reviewer", json={"reviewer": uid(owner)}).json()["reviewer"]["name"] == "me"
    t = earn(bob)
    assert bob.delete("/api/reviewer").status_code == 409  # a check-off still waits for me
    owner.post(f"/api/tasks/{t['id']}/approve")
    assert bob.delete("/api/reviewer").json()["hasPartner"] is False
    # one person can review several members
    eve = member(app, owner, "eve", reviewer="me")
    bob.put("/api/reviewer", json={"reviewer": "me"})
    assert [m["name"] for m in owner.get("/api/me").json()["reviewees"]] == ["bob", "eve"]
    assert [m["reviewer"]["name"] for m in owner.get("/api/members").json() if m["reviewer"]] == ["me", "me"]
    assert eve.get("/api/me").json()["reviewer"]["name"] == "me"


def test_the_old_add_partner_call_names_a_reviewer(owner, app):
    r = owner.post("/api/users", json={"name": "pal", "password": "partner-pass"}).json()
    assert r["role"] == "member"
    assert owner.get("/api/me").json()["reviewer"] == {"id": r["id"], "name": "pal"}
    assert owner.post("/api/users", json={"name": "pal2", "password": "partner-pass"}).status_code == 409
    login(app, "pal", "partner-pass")


def test_the_scheduler_works_per_member(owner, bob, store, ntfy_log):
    owner.patch("/api/settings", json={"reminderMinutes": 30})
    bob.patch("/api/settings", json={"reminderMinutes": 120})
    topic(owner, "me-topic")
    topic(bob, "bob-topic")
    soon = iso(now() + timedelta(minutes=90))
    owner.post("/api/tasks", json={"title": "mine soon", "points": 5, "due": soon})
    bob.post("/api/tasks", json={"title": "bobs soon", "points": 5, "due": soon})
    owner.post("/api/tasks", json={"title": "mine late", "points": 10, "due": iso(now() - timedelta(minutes=5))})
    assert {k: v for k, v in scheduler.tick(store).items() if k != "backup"} == {"penalized": 1, "reminded": 1}
    assert balance(owner) == -5 and balance(bob) == 0
    sent = {(n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log}
    assert sent == {("bob-topic", "Due soon: bobs soon"), ("me-topic", "Overdue: mine late")}
    assert [n["title"] for n in bob.get("/api/notifications").json()] == ["Due soon: bobs soon"]
    assert [n["title"] for n in owner.get("/api/notifications").json()] == ["Overdue: mine late"]
