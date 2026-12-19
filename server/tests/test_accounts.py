"""Account upkeep: passwords and reset links, sign-ins, attempt limits, closing and reopening, deleting, the admin
role, names, partner requests, blocks, the member list, your data from a backup, and several accounts on a device.

Cast: "me" (the admin), "bob" and "carol" (members).
"""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from bounty import backup, scheduler
from bounty.db import iso, now
from conftest import contact, login, member, pair_app, topic, uid


@pytest.fixture
def bob(app, owner):
    return member(app, owner, "bob")


@pytest.fixture
def carol(app, owner):
    return member(app, owner, "carol")


def task(c, title, points=10, **kw):
    r = c.post("/api/tasks", json={"title": title, "points": points, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def overdue(hours=3):
    return iso(now() - timedelta(hours=hours))


# --- passwords --------------------------------------------------------------------------------------

def test_changing_your_password_ends_your_other_sign_ins(app, bob):
    phone = login(app, "bob", "bob-pass-1")
    assert bob.post("/api/password", json={"current": "wrong-pass", "new": "bob-pass-2"}).status_code == 403
    assert bob.post("/api/password", json={"current": "bob-pass-1", "new": "short"}).status_code == 400
    r = bob.post("/api/password", json={"current": "bob-pass-1", "new": "bob-pass-2"})
    assert r.status_code == 200, r.text
    assert [s["current"] for s in r.json()["sessions"]] == [True]
    assert bob.get("/api/me").status_code == 200  # this sign-in stays
    assert phone.get("/api/me").status_code == 401  # the others end
    assert TestClient(app).post("/api/login", json={"name": "bob", "password": "bob-pass-1"}).status_code == 401
    login(app, "bob", "bob-pass-2")


def test_wrong_current_passwords_are_limited(bob):
    for _ in range(10):
        assert bob.post("/api/password", json={"current": "nope-nope", "new": "bob-pass-2"}).status_code == 403
    r = bob.post("/api/password", json={"current": "bob-pass-1", "new": "bob-pass-2"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


def test_the_admin_makes_a_reset_link_that_works_once(app, owner, bob, client, ntfy_log):
    assert bob.post("/api/password/reset-links", json={"member": "carol"}).status_code == 403
    first = owner.post("/api/password/reset-links", json={"member": "bob"}).json()
    link = owner.post("/api/password/reset-links", json={"member": "bob"}).json()
    assert link["token"].startswith("bty_reset_") and link["path"] == f"/#reset={link['token']}"
    assert client.get(f"/api/password/reset/{first['token']}").json() == {"valid": False}  # replaced by the new one
    assert client.get(f"/api/password/reset/{link['token']}").json() == {"valid": True, "name": "bob"}
    # a reset token reaches nothing else
    assert client.get("/api/me", headers={"Authorization": f"Bearer {link['token']}"}).status_code == 401
    fresh = TestClient(app)
    assert fresh.post("/api/password/reset", json={"token": link["token"], "password": "short"}).status_code == 400
    r = fresh.post("/api/password/reset", json={"token": link["token"], "password": "bob-new-pass"})
    assert r.status_code == 200 and r.json()["user"]["name"] == "bob"
    assert fresh.get("/api/me").json()["user"]["name"] == "bob"  # logged in
    assert bob.get("/api/me").status_code == 401  # every older sign-in ended
    assert fresh.post("/api/password/reset", json={"token": link["token"], "password": "again-pass"}).status_code == 403
    assert client.get(f"/api/password/reset/{link['token']}").json() == {"valid": False}
    login(app, "bob", "bob-new-pass")


def test_reset_links_expire(app, owner, bob, store, client):
    link = owner.post("/api/password/reset-links", json={"member": "bob"}).json()
    store.run("UPDATE reset_links SET expires = ?", iso(now() - timedelta(minutes=1)))
    assert client.post("/api/password/reset", json={"token": link["token"], "password": "bob-new-pass"}).status_code == 403


def test_recover_makes_a_reset_link_on_the_server_itself(app, owner, store, tmp_path, monkeypatch, capsys):
    """The admin forgot their password: `bounty recover` reads the database directly."""
    from bounty import cli
    assert cli.main(["--json", "recover", "me", "--data", str(tmp_path)]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["member"]["name"] == "me" and got["token"].startswith("bty_reset_")
    r = TestClient(app).post("/api/password/reset", json={"token": got["token"], "password": "brand-new-pass"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin"


# --- sign-ins ---------------------------------------------------------------------------------------

def test_listing_and_ending_sign_ins(app, bob):
    laptop = TestClient(app)
    laptop.post("/api/login", json={"name": "bob", "password": "bob-pass-1", "label": "laptop"},
                headers={"user-agent": "Firefox"})
    phone = login(app, "bob", "bob-pass-1")
    ss = laptop.get("/api/sessions").json()
    assert len(ss) == 3 and sum(s["current"] for s in ss) == 1
    mine = next(s for s in ss if s["current"])
    assert mine["label"] == "laptop" and mine["agent"] == "Firefox"
    other = next(s for s in ss if not s["current"])
    assert laptop.delete(f"/api/sessions/{other['id']}").status_code == 200
    assert laptop.delete(f"/api/sessions/{other['id']}").status_code == 404
    assert laptop.post("/api/sessions/end-others").json() == {"ended": 1}
    assert bob.get("/api/me").status_code == 401 and phone.get("/api/me").status_code == 401
    assert laptop.get("/api/me").status_code == 200


def test_nobody_ends_anyone_elses_sign_in(app, owner, bob, store):
    theirs = store.one("SELECT rowid FROM sessions WHERE user_id = ?", uid(owner))["rowid"]
    assert bob.delete(f"/api/sessions/{theirs}").status_code == 404
    assert owner.get("/api/me").status_code == 200


def test_a_sign_in_unused_for_months_ends(bob, store):
    store.run("UPDATE sessions SET last_used = ?", iso(now() - timedelta(days=91)))
    assert bob.get("/api/me").status_code == 401
    assert store.one("SELECT COUNT(*) AS n FROM sessions")["n"] == 1  # only the admin's is left


def test_a_sign_in_in_use_stays(bob, store):
    store.run("UPDATE sessions SET last_used = ?", iso(now() - timedelta(days=89)))
    assert bob.get("/api/me").status_code == 200
    assert store.one("SELECT MIN(last_used) AS t FROM sessions")["t"] >= iso(now() - timedelta(days=89, minutes=1))


# --- attempt limits ---------------------------------------------------------------------------------

def test_wrong_passwords_lock_the_name_for_a_while(app, bob):
    c = TestClient(app)
    for _ in range(10):
        assert c.post("/api/login", json={"name": "Bob", "password": "guess-guess"}).status_code == 401
    r = c.post("/api/login", json={"name": "bob", "password": "bob-pass-1"})
    assert r.status_code == 429 and "Try again in" in r.json()["detail"] and int(r.headers["retry-after"]) > 0
    login(app, "me", "owner-pass")  # other names are fine


def test_a_right_password_clears_the_count(app, bob):
    c = TestClient(app)
    for _ in range(9):
        c.post("/api/login", json={"name": "bob", "password": "guess-guess"})
    login(app, "bob", "bob-pass-1")
    for _ in range(9):
        assert c.post("/api/login", json={"name": "bob", "password": "guess-guess"}).status_code == 401


def test_sign_ups_from_one_address_are_limited(app, owner):
    c = TestClient(app)
    for i in range(20):
        assert c.post("/api/signup", json={"name": f"u{i}", "password": "pass-pass-1"}).status_code == 200
    assert c.post("/api/signup", json={"name": "u99", "password": "pass-pass-1"}).status_code == 429


# --- closing, reopening, deleting -------------------------------------------------------------------

def test_the_admin_closes_and_reopens_an_account(app, owner, bob, carol, store, client, ntfy_log):
    topic(bob, "bob-topic")
    topic(carol, "carol-topic")
    bob.put("/api/partner", json={"partner": "carol"})
    carol.post("/api/partner/requests/bob/accept")
    p = owner.post("/api/projects", json={"name": "House"}).json()
    owner.post(f"/api/projects/{p['id']}/members", json={"member": "bob"})
    token = pair_app(bob, client)
    t = task(bob, "Gym", due=iso(now() + timedelta(minutes=30)))
    bob_id = uid(bob)
    assert bob.post(f"/api/members/{uid(carol)}/close").status_code == 403  # members can't close others
    r = owner.post(f"/api/members/{bob_id}/close")
    assert r.status_code == 200 and r.json()["disabled"]
    # can't sign in; sessions and apps stop
    assert bob.get("/api/me").status_code == 401
    r = TestClient(app).post("/api/login", json={"name": "bob", "password": "bob-pass-1"})
    assert r.status_code == 403 and "closed" in r.json()["detail"]
    assert client.get("/api/v1/wallet", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    # let go: the partner is told, the shared project is left
    assert ("carol-topic", "bob's account was closed") in [(n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log]
    assert carol.get("/api/me").json()["partnerOf"] == []
    assert [m["name"] for m in owner.get(f"/api/projects/{p['id']}/shared").json()["people"]] == ["me"]
    # nothing is charged or sent while closed
    store.run("UPDATE tasks SET due = ? WHERE id = ?", overdue(), t["id"])
    before = len(ntfy_log)
    scheduler.tick(store)
    assert store.one("SELECT penalized FROM tasks WHERE id = ?", t["id"])["penalized"] == 0
    assert not [n for n in ntfy_log[before:] if n["url"].endswith("bob-topic")]
    # only the admin sees closed accounts
    assert "bob" not in [m["name"] for m in carol.get("/api/members").json()]
    assert next(m for m in owner.get("/api/members").json() if m["name"] == "bob")["disabled"]
    assert carol.post("/api/contacts", json={"member": "bob"}).status_code == 404
    # reopening charges nothing for what fell due meanwhile
    assert owner.post(f"/api/members/{uid(carol)}/reopen").json()["disabled"] is None  # wasn't closed: no change
    assert owner.post(f"/api/members/{bob_id}/reopen").json()["disabled"] is None
    scheduler.tick(store)
    bob = login(app, "bob", "bob-pass-1")
    assert bob.get("/api/wallet").json()["balance"] == 0
    assert client.get("/api/v1/wallet", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_closing_your_own_account(app, owner, bob, ntfy_log):
    topic(owner, "me-topic")
    task(bob, "Gym")
    assert bob.post("/api/account/close", json={"password": "wrong-pass"}).status_code == 403
    assert bob.post("/api/account/close", json={"password": "bob-pass-1"}).status_code == 200
    assert bob.get("/api/me").status_code == 401
    assert ("me-topic", "bob closed their account") in [(n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log]
    # the admin can't close their own while they're admin
    r = owner.post("/api/account/close", json={"password": "owner-pass"})
    assert r.status_code == 409 and "Hand the admin role" in r.json()["detail"]


def test_deleting_your_own_empty_account(app, owner, bob, carol):
    task(carol, "Gym")
    assert bob.request("DELETE", "/api/account", json={"password": "nope-nope"}).status_code == 403
    assert bob.request("DELETE", "/api/account", json={"password": "bob-pass-1"}).status_code == 200
    assert "bob" not in [m["name"] for m in owner.get("/api/members").json()]
    r = carol.request("DELETE", "/api/account", json={"password": "carol-pass-1"})
    assert r.status_code == 409 and "Close the account instead" in r.json()["detail"]


# --- the admin role ---------------------------------------------------------------------------------

def test_handing_over_the_admin_role(app, owner, bob):
    assert bob.post("/api/admin/hand-over", json={"member": "bob", "password": "bob-pass-1"}).status_code == 403
    assert owner.post("/api/admin/hand-over", json={"member": "bob", "password": "nope-nope"}).status_code == 403
    r = owner.post("/api/admin/hand-over", json={"member": "bob", "password": "owner-pass"})
    assert r.status_code == 200 and r.json()["role"] == "admin"
    assert bob.get("/api/me").json()["isAdmin"] is True
    assert owner.get("/api/me").json()["isAdmin"] is False
    assert owner.post("/api/members", json={"name": "x", "password": "x-pass-1"}).status_code == 403
    # now the old admin can close their own account
    assert owner.post("/api/account/close", json={"password": "owner-pass"}).status_code == 200


# --- names ------------------------------------------------------------------------------------------

def test_renaming_yourself(app, owner, bob):
    assert bob.patch("/api/me", json={"name": "ME"}).status_code == 400  # names are unique, ignoring case
    assert bob.patch("/api/me", json={"name": "  "}).status_code == 400
    r = bob.patch("/api/me", json={"name": "Robert  "})
    assert r.status_code == 200 and r.json()["user"]["name"] == "Robert"
    login(app, "robert", "bob-pass-1")  # log in with the new name, any case
    assert owner.post("/api/members", json={"name": "ROBERT", "password": "x-pass-11"}).status_code == 400


# --- partner requests -------------------------------------------------------------------------------

def test_declining_and_leaving_a_partnership(app, owner, bob, carol, ntfy_log):
    topic(bob, "bob-topic")
    bob.put("/api/partner", json={"partner": "carol"})
    assert carol.post("/api/partner/requests/bob/decline").status_code == 200
    me = bob.get("/api/me").json()
    assert me["partner"] is None and me["partnerPending"] is None
    titles = [(n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log]
    assert ("bob-topic", "carol won't be your accountability partner") in titles
    # an unanswered request gives no access: no failures reach carol, carol can't offer
    bob.put("/api/partner", json={"partner": "carol"})
    task(bob, "Late", due=overdue())
    scheduler.tick(app.state.store)
    assert carol.get("/api/partner/failures").json()["members"] == []
    assert carol.post("/api/offers", json={"to": "bob", "title": "x", "points": 1}).status_code == 403
    carol.post("/api/partner/requests/bob/accept")
    assert [m["name"] for m in carol.get("/api/partner/failures").json()["members"]] == ["bob"]
    # the partner can step down; the member is told
    assert carol.delete("/api/partner/of/bob").json()["partnerOf"] == []
    assert carol.delete("/api/partner/of/bob").status_code == 404
    assert bob.get("/api/me").json()["partner"] is None
    assert ("bob-topic", "carol stopped being your accountability partner") in [
        (n["url"].rsplit("/", 1)[1], n["title"]) for n in ntfy_log]


# --- blocks -----------------------------------------------------------------------------------------

def test_blocking_undoes_every_tie_and_prevents_new_ones(app, owner, bob, carol):
    bob.put("/api/partner", json={"partner": "carol"})
    carol.post("/api/partner/requests/bob/accept")
    contact(bob, "carol")
    contact(carol, "bob")
    p = carol.post("/api/projects", json={"name": "Garden"}).json()
    carol.post(f"/api/projects/{p['id']}/members", json={"member": "bob"})
    o = carol.post("/api/offers", json={"to": "bob", "title": "Weed", "points": 2}).json()
    assert [b["name"] for b in bob.post("/api/blocks", json={"member": "carol"}).json()] == ["carol"]
    assert bob.get("/api/me").json()["partner"] is None
    assert bob.get("/api/contacts").json() == [] and carol.get("/api/contacts").json() == []
    assert [m["name"] for m in carol.get(f"/api/projects/{p['id']}/shared").json()["people"]] == ["carol"]
    assert next(x for x in bob.get("/api/offers").json() if x["id"] == o["id"])["status"] == "withdrawn"
    # nothing new either way, and carol doesn't see bob
    assert carol.put("/api/partner", json={"partner": "bob"}).status_code == 404
    assert bob.put("/api/partner", json={"partner": "carol"}).status_code == 404
    assert carol.post("/api/contacts", json={"member": "bob"}).status_code == 404
    assert carol.post(f"/api/projects/{p['id']}/members", json={"member": "bob"}).status_code == 404
    assert carol.post("/api/offers", json={"to": "bob", "title": "x", "points": 1}).status_code == 404
    assert "bob" not in [m["name"] for m in carol.get("/api/members").json()]
    assert next(m for m in bob.get("/api/members").json() if m["name"] == "carol")["isBlocked"] is True
    # a shared project of someone else's doesn't open a way round it
    h = owner.post("/api/projects", json={"name": "Hall"}).json()
    for n in ("bob", "carol"):
        owner.post(f"/api/projects/{h['id']}/members", json={"member": n})
    assert carol.post("/api/offers", json={"to": "bob", "title": "x", "points": 1, "projectId": h["id"]}).status_code == 404
    assert bob.delete("/api/blocks/carol").json() == []
    assert carol.post("/api/contacts", json={"member": "bob"}).status_code == 200


# --- the member list --------------------------------------------------------------------------------

def test_the_member_list_can_show_only_connections(app, owner, bob, carol):
    assert owner.patch("/api/settings", json={"memberList": "nobody"}).status_code == 400
    assert bob.patch("/api/settings", json={"memberList": "connected"}).status_code == 403
    assert owner.patch("/api/settings", json={"memberList": "connected"}).json()["memberList"] == "connected"
    assert [m["name"] for m in bob.get("/api/members").json()] == ["bob"]
    assert [m["name"] for m in owner.get("/api/members").json()] == ["me", "bob", "carol"]  # the admin sees all
    # by exact name still works, and then they're connected
    contact(bob, "carol")
    assert [m["name"] for m in bob.get("/api/members").json()] == ["bob", "carol"]
    assert [m["name"] for m in carol.get("/api/members").json()] == ["bob", "carol"]
    bob.put("/api/partner", json={"partner": "me"})  # a request shows both ways too
    assert "bob" in [m["name"] for m in owner.get("/api/members").json()]


# --- your data from a backup ------------------------------------------------------------------------

def test_getting_your_own_tasks_back_from_a_backup(app, owner, bob, carol, store):
    gone = task(bob, "Passport")
    task(bob, "Keep")
    task(carol, "Carol's")
    name = backup.now_backup(store)["name"]
    bob.delete(f"/api/tasks/{gone['id']}")
    assert [b["name"] for b in bob.get("/api/backups/mine").json()] == [name]
    assert bob.get("/api/backups/nope.db/export").status_code == 404
    assert bob.get("/api/backups/..%2Fbounty.db/export").status_code == 404
    doc = bob.get(f"/api/backups/{name}/export").json()
    assert {t["title"] for t in doc["tasks"]} == {"Passport", "Keep"} and doc["user"]["name"] == "bob"
    r = bob.post("/api/import", params={"format": "bounty"}, content=bob.get(f"/api/backups/{name}/export").content,
                 headers={"content-type": "application/json"}).json()
    assert r["created"] == 1  # "Keep" is still here
    assert {t["title"] for t in bob.get("/api/tasks").json()} == {"Passport", "Keep"}
    # a member who signed up after the backup has nothing in it
    eve = member(app, owner, "eve")
    assert eve.get(f"/api/backups/{name}/export").status_code == 404


# --- several accounts on one device -----------------------------------------------------------------

def test_switching_between_accounts_on_one_device(app, owner, bob):
    d = TestClient(app)
    d.post("/api/login", json={"name": "me", "password": "owner-pass"})
    d.post("/api/login", json={"name": "bob", "password": "bob-pass-1", "keep": True})
    accts = d.get("/api/device/accounts").json()
    assert [(a["name"], a["current"]) for a in accts] == [("bob", True), ("me", False)]
    assert d.get("/api/me").json()["user"]["name"] == "bob"
    assert d.post("/api/device/switch", json={"userId": uid(owner)}).json()["user"]["name"] == "me"
    assert d.get("/api/me").json()["user"]["name"] == "me"
    assert d.post("/api/device/switch", json={"userId": 999}).status_code == 404
    # logging out moves to the other account
    r = d.post("/api/logout").json()
    assert r["switchedTo"]["name"] == "bob"
    assert d.get("/api/me").json()["user"]["name"] == "bob"
    assert d.post("/api/logout").json()["switchedTo"] is None
    assert d.get("/api/me").status_code == 401
    # logging in without keep replaces (and ends) the current sign-in
    d.post("/api/login", json={"name": "me", "password": "owner-pass"})
    d.post("/api/login", json={"name": "bob", "password": "bob-pass-1"})
    assert [a["name"] for a in d.get("/api/device/accounts").json()] == ["bob"]
