"""Members with separate wallets: nobody sees anyone else's data. (Partners and contacts: test_partners.py.)

Cast: "me" (the admin), "pal" (my partner: the `partner` fixture), "bob" (a member) and "carol" (bob's partner).
"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from bounty import scheduler
from bounty.db import iso, now
from conftest import member, pair_app, topic, uid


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
    assert bob.put("/api/partner", json={"partner": "carol"}).json()["partnerPending"]["name"] == "carol"
    assert c.post("/api/partner/requests/bob/accept").json()["partnerOf"] == [{"id": uid(bob), "name": "bob"}]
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
                 "/api/offers", "/api/capture", "/api/apps"):
        assert bob.get(path, params={"member": me}).status_code == 403, path
    assert bob.post("/api/tasks", params={"member": me}, json={"title": "x", "points": 1}).status_code == 403
    assert bob.post("/api/ledger/adjust", params={"member": me}, json={"points": 99, "note": "gift"}).status_code == 403
    assert owner.post(f"/api/tasks/{t['id']}/undo").status_code == 404  # nor I bob's
    # a member corrects their own points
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
    for path in ("/api/members", "/api/me", "/api/partner/failures", "/api/tasks"):
        assert fresh.get(path, headers={"Authorization": f"Bearer {app_token}"}).status_code == 403
        assert fresh.get(path, headers={"Authorization": f"Bearer {inv}"}).status_code == 401
    assert fresh.put("/api/partner", json={"partner": "me"}, headers={"Authorization": f"Bearer {inv}"}).status_code == 401
    assert fresh.get(f"/api/inbox/{inv}").json() == {"label": "Sam", "owner": "bob"}


def test_a_partner_sees_none_of_the_members_data(owner, partner, bob, carol):
    me, b = uid(owner), uid(bob)
    bt = earn(bob, "bob's chore", 12)
    assert carol.get("/api/tasks", params={"member": b}).status_code == 403
    assert carol.get("/api/wallet", params={"member": b}).status_code == 403
    assert carol.get(f"/api/tasks/{bt['id']}").status_code == 404
    assert carol.post("/api/tasks", params={"member": b}, json={"title": "x", "points": 1}).status_code == 403
    assert carol.post("/api/ledger/adjust", params={"member": b}, json={"points": 3, "note": "bonus"}).status_code == 403
    for gone in ("/api/review", "/api/changes"):
        assert carol.get(gone).status_code == 404
    assert carol.post(f"/api/tasks/{bt['id']}/approve").status_code in (404, 405)
    # a check-off is final at once; the member undoes it if they like
    assert bt["id"] and bob.get(f"/api/tasks/{bt['id']}").json()["status"] == "approved"
    assert balance(bob) == 12 and balance(owner) == 0 and me


def test_the_scheduler_works_per_member(owner, bob, store, ntfy_log):
    owner.patch("/api/settings", json={"reminderMinutes": 30})
    bob.patch("/api/settings", json={"reminderMinutes": 120})
    topic(owner, "me-topic")
    topic(bob, "bob-topic")
    soon = iso(now() + timedelta(minutes=90))
    owner.post("/api/tasks", json={"title": "mine soon", "points": 5, "due": soon})
    bob.post("/api/tasks", json={"title": "bobs soon", "points": 5, "due": soon})
    owner.post("/api/tasks", json={"title": "mine late", "points": 10, "due": iso(now() - timedelta(hours=3))})
    assert {k: v for k, v in scheduler.tick(store).items() if k != "backup"} == {"penalized": 1, "reminded": 1}
    assert balance(owner) == -5 and balance(bob) == 0
    sent = {(n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log}
    assert sent == {("bob-topic", "Due soon: bobs soon"), ("me-topic", "Overdue: mine late")}
    assert [n["title"] for n in bob.get("/api/notifications").json()] == ["Due soon: bobs soon"]
    assert [n["title"] for n in owner.get("/api/notifications").json()] == ["Overdue: mine late"]
