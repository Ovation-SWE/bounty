"""P6 of pressure and recovery: temptation bundles (bundles.py)."""

from datetime import timedelta

from conftest import pair_app

from bounty.db import iso, now


def setup(owner, client):
    owner.put("/api/allowance/settings", json={"allowanceMode": True})
    token = pair_app(owner, client)
    h = {"Authorization": f"Bearer {token}"}
    app_id = client.get("/api/v1/me", headers=h).json()["id"]
    t = owner.post("/api/tasks", json={"title": "thesis", "points": 5}).json()
    return h, app_id, t


def test_free_while_the_session_runs(owner, client, store):
    h, app_id, t = setup(owner, client)
    b = owner.post(f"/api/tasks/{t['id']}/bundles", json={"appId": app_id, "item": "podcasts"}).json()
    assert b["app"]["name"] == "Narrate" and b["item"] == "podcasts"
    assert owner.get(f"/api/tasks/{t['id']}/bundles").json()[0]["id"] == b["id"]
    assert client.get("/api/v1/allowance", headers=h).json()["bundles"] == []  # no session yet
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 25}).json()
    open_ = client.get("/api/v1/allowance", headers=h).json()["bundles"]
    assert open_ == [{"item": "podcasts", "session": f"w{w['id']}", "until": open_[0]["until"]}]
    r = client.post("/api/v1/usage", headers=h, json={"item": "podcasts", "seconds": 600, "idem_key": "a",
                                                    "session": f"w{w['id']}"}).json()
    assert r["usedMin"] == 0  # free
    r = client.post("/api/v1/usage", headers=h, json={"item": "music", "seconds": 600, "idem_key": "b",
                                                    "session": f"w{w['id']}"}).json()
    assert r["usedMin"] == 10  # not the bundled item
    owner.post(f"/api/work/{w['id']}/stop", json={})
    assert client.get("/api/v1/allowance", headers=h).json()["bundles"] == []
    r = client.post("/api/v1/usage", headers=h, json={"item": "podcasts", "seconds": 600, "idem_key": "c",
                                                    "session": f"w{w['id']}", "at": iso(now() + timedelta(minutes=1))}).json()
    assert r["usedMin"] == 20  # after the session ended: counted
    assert owner.get("/api/wallet").json()["balance"] == 0  # never the ledger
    free = [u for u in owner.get("/api/allowance/usage").json() if u["free"]]
    assert len(free) == 1 and free[0]["item"] == "podcasts"


def test_a_whole_app_bundle_and_a_forged_session(owner, client, partner):
    h, app_id, t = setup(owner, client)
    owner.post(f"/api/tasks/{t['id']}/bundles", json={"appId": app_id})
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 5}).json()
    r = client.post("/api/v1/usage", headers=h, json={"item": "anything", "seconds": 120, "idem_key": "a",
                                                    "session": f"w{w['id']}"}).json()
    assert r["usedMin"] == 0
    r = client.post("/api/v1/usage", headers=h, json={"item": "anything", "seconds": 120, "idem_key": "b",
                                                    "session": "w999"}).json()
    assert r["usedMin"] == 2


def test_only_the_member_bundles_their_own_apps(owner, client, partner):
    h, app_id, t = setup(owner, client)
    assert partner.post(f"/api/tasks/{t['id']}/bundles", json={"appId": app_id}).status_code == 404
    assert owner.post(f"/api/tasks/{t['id']}/bundles", json={"appId": 999}).status_code == 404
    b = owner.post(f"/api/tasks/{t['id']}/bundles", json={"appId": app_id}).json()
    assert owner.post(f"/api/tasks/{t['id']}/bundles", json={"appId": app_id}).status_code == 409
    assert partner.get(f"/api/tasks/{t['id']}/bundles").status_code == 404 and b["id"]  # nobody else reads them
    assert partner.delete(f"/api/bundles/{b['id']}").status_code == 404
    assert owner.delete(f"/api/bundles/{b['id']}").json() == {"deleted": b["id"]}
