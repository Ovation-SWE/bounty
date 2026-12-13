from fastapi.testclient import TestClient

from conftest import contact, topic, uid

OFFER = {"title": "Walk the dog", "points": 20, "to": "me"}  # pal is my partner, so pal may offer me tasks


def invite(owner, label="Sam"):
    r = owner.post("/api/invites", json={"label": label})
    assert r.status_code == 200, r.text
    return r.json()


def test_partner_offer_with_penalty_is_accepted_into_a_task(owner, partner, ntfy_log, store):
    topic(owner, "me-topic")
    o = partner.post("/api/offers", json={**OFFER, "penalty": 8, "tags": "pets"}).json()
    assert o["status"] == "pending" and o["penalty"] == 8 and o["fromPartner"] and o["from"] == "pal"
    assert any(n["url"].endswith("/me-topic") and "Offer from pal" in n["title"] for n in ntfy_log)
    assert owner.get("/api/tasks").json() == []  # nothing on the list until accepted

    r = owner.post(f"/api/offers/{o['id']}/accept", json={"points": 25}).json()
    t = r["task"]
    assert (t["title"], t["points"], t["penalty"], t["tags"], t["offeredBy"]) == ("Walk the dog", 25, 8, ["pets"], "pal")
    assert r["offer"]["status"] == "accepted" and r["offer"]["taskId"] == t["id"]
    assert owner.post(f"/api/offers/{o['id']}/accept").status_code == 409
    assert owner.post(f"/api/offers/{o['id']}/decline").status_code == 409


def test_partner_offer_without_penalty_charges_nothing(owner, partner):
    o = partner.post("/api/offers", json=OFFER).json()
    t = owner.post(f"/api/offers/{o['id']}/accept").json()["task"]
    assert t["penalty"] == 0  # a punishment is opt-in, not the usual half


def test_guest_offers_through_an_invite_link(client, owner, partner):
    inv = invite(owner)
    token = inv["token"]
    assert inv["path"] == f"/offer.html#{token}"
    assert client.get(f"/api/inbox/{token}").json() == {"label": "Sam", "owner": "me"}

    stranger = TestClient(client.app)  # no login at all
    assert stranger.post(f"/api/inbox/{token}", json={**OFFER}).status_code == 400  # needs a name
    r = stranger.post(f"/api/inbox/{token}", json={**OFFER, "name": "Sam K"})
    assert r.status_code == 200 and r.json()["from"] == "Sam K" and not r.json()["fromPartner"]

    # nobody can punish through a link
    r = stranger.post(f"/api/inbox/{token}", json={**OFFER, "name": "Sam K", "penalty": 5})
    assert r.status_code == 403
    assert stranger.post(f"/api/inbox/{token}", json={**OFFER, "name": "Sam", "penalty": 0}).status_code == 200

    # a guest can't read or accept anything
    assert stranger.get("/api/offers").status_code == 401
    assert stranger.post("/api/offers/1/accept", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    # the partner doesn't see guest offers; the owner does
    assert partner.get("/api/offers").json() == []
    assert len(owner.get("/api/offers").json()) == 2


def test_invite_token_never_reaches_the_rest_of_the_api(client, owner):
    token = invite(owner)["token"]
    h = {"Authorization": f"Bearer {token}"}
    for path in ("/api/tasks", "/api/wallet", "/api/offers", "/api/me"):
        assert client.get(path, headers=h).status_code == 401
    assert client.get("/api/v1/wallet", headers=h).status_code == 401


def test_revoked_or_made_up_links_stop_working(client, owner):
    inv = invite(owner)
    assert client.get("/api/inbox/bty_inv_nope").status_code == 404
    assert owner.delete(f"/api/invites/{inv['id']}").status_code == 200
    assert client.post(f"/api/inbox/{inv['token']}", json={**OFFER, "name": "x"}).status_code == 404
    assert [i["revoked"] for i in owner.get("/api/invites").json()] == [True]
    assert "token" not in owner.get("/api/invites").json()[0]


def test_only_the_recipient_decides_and_invites_are_each_members_own(owner, partner):
    # every member has their own invite links; the owner doesn't see the partner's
    assert partner.post("/api/invites", json={"label": "x"}).status_code == 200
    assert [i["label"] for i in partner.get("/api/invites").json()] == ["x"]
    assert owner.get("/api/invites").json() == []
    o = partner.post("/api/offers", json=OFFER).json()
    assert partner.post(f"/api/offers/{o['id']}/accept").status_code == 403
    assert partner.post(f"/api/offers/{o['id']}/decline").status_code == 403
    assert owner.post("/api/offers", json={**OFFER, "to": "me"}).status_code == 403  # yourself: just add a task
    # I'm not pal's partner, so pal has to add me before I can offer pal a task
    assert owner.post("/api/offers", json={**OFFER, "to": "pal"}).status_code == 403
    contact(partner, "me")
    back = owner.post("/api/offers", json={**OFFER, "to": uid(partner), "penalty": 3}).json()
    assert back["penalty"] == 3
    assert back["toUserId"] == uid(partner) and back["fromUserId"] == uid(owner)
    assert partner.post(f"/api/offers/{back['id']}/accept").json()["task"]["userId"] == uid(partner)


def test_decline_and_withdraw(owner, partner, ntfy_log, store):
    topic(partner, "pal-topic")
    a = partner.post("/api/offers", json=OFFER).json()
    b = partner.post("/api/offers", json=OFFER).json()
    r = owner.post(f"/api/offers/{a['id']}/decline", json={"note": "not this week"}).json()
    assert r["status"] == "declined" and r["declineNote"] == "not this week"
    assert any(n["url"].endswith("/pal-topic") and n["title"].startswith("Declined") for n in ntfy_log)
    assert owner.get("/api/tasks").json() == []
    assert owner.post(f"/api/offers/{b['id']}/withdraw").status_code == 403
    assert partner.post(f"/api/offers/{b['id']}/withdraw").json()["status"] == "withdrawn"
    assert owner.post(f"/api/offers/{b['id']}/accept").status_code == 409
    assert [o["status"] for o in owner.get("/api/offers?status=pending").json()] == []


def test_retries_count_once_and_inputs_are_checked(client, owner, partner):
    token = invite(owner)["token"]
    body = {**OFFER, "name": "Sam", "idem_key": "k1"}
    first = client.post(f"/api/inbox/{token}", json=body).json()
    assert client.post(f"/api/inbox/{token}", json=body).json()["id"] == first["id"]
    assert len(owner.get("/api/offers").json()) == 1
    assert partner.post("/api/offers", json={"title": "x", "points": 0}).status_code == 400
    assert partner.post("/api/offers", json={**OFFER, "repeat": "daily"}).status_code == 400
    # accepting changes only points, penalty and due
    o = partner.post("/api/offers", json=OFFER).json()
    assert owner.post(f"/api/offers/{o['id']}/accept", json={"title": "x"}).status_code == 400


def test_pending_offers_per_link_are_capped(client, owner):
    token = invite(owner)["token"]
    for i in range(20):
        assert client.post(f"/api/inbox/{token}", json={**OFFER, "name": "Sam"}).status_code == 200
    assert client.post(f"/api/inbox/{token}", json={**OFFER, "name": "Sam"}).status_code == 429


def test_accepted_offer_goes_through_the_normal_lifecycle(owner, partner):
    o = partner.post("/api/offers", json={**OFFER, "penalty": 5, "due": "2020-01-01T00:00:00Z"}).json()
    t = owner.post(f"/api/offers/{o['id']}/accept").json()["task"]
    assert t["overdue"] is True
    r = owner.post(f"/api/tasks/{t['id']}/done").json()
    assert r["wallet"]["balance"] == 20 and r["task"]["status"] == "approved"


def test_an_older_database_gains_the_offered_by_column(tmp_path):
    import sqlite3

    from bounty.db import Store
    from bounty.db_schema import BASE_SCHEMA

    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript(BASE_SCHEMA)  # as every database from before versioned migrations: no offered_by, version 0
    c.commit()
    c.close()
    s = Store(path)
    assert "offered_by" in {r["name"] for r in s.all("PRAGMA table_info(tasks)")}
