"""Signing up: open, invite-only (join links) and closed servers."""

from datetime import timedelta

from fastapi.testclient import TestClient

from bounty.db import iso, now
from conftest import login, member


def sign_up(app, name, join=None):
    c = TestClient(app)
    r = c.post("/api/signup", json={"name": name, "password": f"{name}-pass-1", "join": join})
    return c, r


def set_mode(owner, mode):
    r = owner.patch("/api/settings", json={"signup": mode})
    assert r.status_code == 200, r.text
    assert r.json()["signup"] == mode


def test_no_sign_up_before_setup(client):
    assert client.get("/api/hello").json()["needsSetup"] is True
    r = client.post("/api/signup", json={"name": "eve", "password": "eve-pass-1"})
    assert r.status_code == 409


def test_open_by_default(app, owner, client):
    assert client.get("/api/hello").json()["signup"] == "open"
    c, r = sign_up(app, "eve")
    assert r.status_code == 200, r.text
    assert r.json()["user"]["role"] == "member"
    me = c.get("/api/me").json()  # logged in by the cookie
    assert me["user"]["name"] == "eve" and me["isAdmin"] is False
    assert c.get("/api/wallet").json()["balance"] == 0
    assert "eve" in [m["name"] for m in owner.get("/api/members").json()]
    login(app, "eve", "eve-pass-1")


def test_names_and_passwords_are_checked(app, owner):
    assert sign_up(app, "me")[1].status_code == 400  # taken
    r = TestClient(app).post("/api/signup", json={"name": "eve", "password": "short"})
    assert r.status_code == 400


def test_only_the_admin_sets_the_mode(app, owner):
    bob = member(app, owner, "bob")
    assert bob.patch("/api/settings", json={"signup": "closed"}).status_code == 403
    assert owner.patch("/api/settings", json={"signup": "sometimes"}).status_code == 400
    assert bob.get("/api/settings").json()["signup"] == "open"


def test_closed(app, owner, client):
    set_mode(owner, "closed")
    assert client.get("/api/hello").json()["signup"] == "closed"
    assert sign_up(app, "eve")[1].status_code == 403
    assert owner.post("/api/join-links", json={}).status_code == 409
    assert owner.post("/api/members", json={"name": "eve", "password": "eve-pass-1"}).status_code == 200


def test_invite_only_needs_a_join_link(app, owner, client):
    set_mode(owner, "invite")
    assert sign_up(app, "eve")[1].status_code == 403
    link = owner.post("/api/join-links", json={"label": "for eve"}).json()
    assert link["token"].startswith("bty_join_") and link["path"] == f"/#join={link['token']}"
    assert client.get(f"/api/signup/{link['token']}").json() == {"valid": True, "from": "me"}
    _, r = sign_up(app, "eve", link["token"])
    assert r.status_code == 200, r.text
    # single use
    assert client.get(f"/api/signup/{link['token']}").json() == {"valid": False}
    assert sign_up(app, "mallory", link["token"])[1].status_code == 403
    got = owner.get("/api/join-links").json()[0]
    assert got["active"] is False and got["usedBy"] is not None and "token" not in got


def test_members_make_links_and_see_only_their_own(app, owner):
    set_mode(owner, "invite")
    bob = member(app, owner, "bob")
    mine = bob.post("/api/join-links", json={"label": "for carol"}).json()
    owner.post("/api/join-links", json={"label": "admin's"})
    assert [j["label"] for j in bob.get("/api/join-links").json()] == ["for carol"]
    assert len(owner.get("/api/join-links").json()) == 2
    carol, r = sign_up(app, "carol", mine["token"])
    assert r.status_code == 200
    # carol can't revoke bob's link; the admin can revoke anyone's
    other = bob.post("/api/join-links", json={}).json()
    assert carol.delete(f"/api/join-links/{other['id']}").status_code == 404
    assert owner.delete(f"/api/join-links/{other['id']}").status_code == 200
    assert sign_up(app, "dave", other["token"])[1].status_code == 403


def test_expired_and_bogus_links(app, owner, store, client):
    set_mode(owner, "invite")
    link = owner.post("/api/join-links", json={}).json()
    store.run("UPDATE join_links SET expires = ? WHERE id = ?", iso(now() - timedelta(minutes=1)), link["id"])
    assert sign_up(app, "eve", link["token"])[1].status_code == 403
    assert sign_up(app, "eve", "bty_join_nope")[1].status_code == 403
    assert client.get("/api/signup/bty_inv_x").json() == {"valid": False}


def test_a_link_given_on_an_open_server_is_used_up(app, owner):
    link = owner.post("/api/join-links", json={}).json()
    assert sign_up(app, "eve", link["token"])[1].status_code == 200
    assert sign_up(app, "eve2", link["token"])[1].status_code == 403
    assert sign_up(app, "eve3")[1].status_code == 200


def test_join_tokens_are_not_logins(app, owner):
    link = owner.post("/api/join-links", json={}).json()
    c = TestClient(app)
    assert c.get("/api/me", headers={"Authorization": f"Bearer {link['token']}"}).status_code == 401


def test_removing_a_member_drops_their_links(app, owner, store):
    bob = member(app, owner, "bob")
    bob.post("/api/join-links", json={})
    bob_id = bob.get("/api/me").json()["user"]["id"]
    assert owner.delete(f"/api/members/{bob_id}").status_code == 200
    assert owner.get("/api/join-links").json() == []
