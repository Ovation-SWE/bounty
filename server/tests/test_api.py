from datetime import timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from bounty import scheduler
from bounty.db import iso, now, parse_time
from conftest import pair_app, topic


def balance(c):
    return c.get("/api/wallet").json()["balance"]


def test_setup_once_and_login(client, owner):
    assert client.get("/api/hello").json()["needsSetup"] is False
    assert client.post("/api/setup", json={"name": "x", "password": "whatever1"}).status_code == 409
    assert client.post("/api/login", json={"name": "me", "password": "nope-nope"}).status_code == 401
    assert client.get("/api/wallet").status_code == 401
    assert owner.get("/api/me").json()["user"]["role"] == "admin"


def test_bearer_token_login(client, owner):
    token = client.post("/api/login", json={"name": "me", "password": "owner-pass"}).json()["token"]
    fresh = TestClient(client.app)
    assert fresh.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_done_without_partner_pays_and_approves(owner):
    t = owner.post("/api/tasks", json={"title": "Clean room", "points": 30}).json()
    assert t["penalty"] == 15
    r = owner.post(f"/api/tasks/{t['id']}/done").json()
    assert r["task"]["status"] == "approved"
    assert r["wallet"]["balance"] == 30
    assert owner.post(f"/api/tasks/{t['id']}/done").status_code == 409
    # without a partner, the owner can still undo
    assert owner.post(f"/api/tasks/{t['id']}/undo").json()["wallet"]["balance"] == 0


def test_partner_review_flow(owner, partner, ntfy_log, store):
    topic(partner, "pal-topic")
    a = owner.post("/api/tasks", json={"title": "Gym", "points": 40}).json()
    b = owner.post("/api/tasks", json={"title": "Taxes", "points": 100}).json()
    assert partner.post(f"/api/tasks/{a['id']}/done").status_code == 403
    owner.post(f"/api/tasks/{a['id']}/done")
    owner.post(f"/api/tasks/{b['id']}/done")
    w = owner.get("/api/wallet").json()
    assert w["balance"] == 140 and w["pending"] == 140  # paid now, reviewable later
    assert any(n["url"].endswith("/pal-topic") and n["title"] == "Review: Gym" for n in ntfy_log)

    assert owner.post(f"/api/tasks/{a['id']}/approve").status_code == 403
    assert partner.post(f"/api/tasks/{a['id']}/approve", json={"note": "nice"}).json()["task"]["status"] == "approved"
    r = partner.post(f"/api/tasks/{b['id']}/reject", json={"note": "not filed"}).json()
    assert r["task"]["status"] == "rejected"
    assert r["wallet"]["balance"] == 40 and r["wallet"]["pending"] == 0
    # approved tasks can't be undone once a partner reviewed them
    assert owner.post(f"/api/tasks/{a['id']}/undo").status_code == 409
    kinds = [e["kind"] for e in owner.get("/api/ledger").json()]
    assert kinds == ["revoke", "earn", "earn"]


def test_validation(owner):
    assert owner.post("/api/tasks", json={"title": "", "points": 5}).status_code == 400
    assert owner.post("/api/tasks", json={"title": "x", "points": 0}).status_code == 400
    assert owner.post("/api/tasks", json={"title": "x", "points": 5, "repeat": "daily"}).status_code == 400
    assert owner.post("/api/tasks", json={"title": "x", "points": 5, "due": "soon"}).status_code == 400
    assert owner.post("/api/tasks", json={"title": "x", "points": 5, "due": iso(), "repeat": "yearly"}).status_code == 400


def test_projects_tags_filters(owner):
    owner.post("/api/tasks", json={"title": "A", "points": 5, "project": "Home", "tags": "chore #quick"})
    owner.post("/api/tasks", json={"title": "B", "points": 5, "project": "Work", "tags": ["deep"]})
    assert owner.get("/api/facets").json() == {"projects": ["Home", "Work"], "tags": ["chore", "deep", "quick"]}
    assert [t["title"] for t in owner.get("/api/tasks", params={"project": "Home"}).json()] == ["A"]
    assert [t["title"] for t in owner.get("/api/tasks", params={"tag": "deep"}).json()] == ["B"]


def test_penalty_once_and_debt_gates_apps(owner, client, store, app):
    token = pair_app(owner, client)
    h = {"Authorization": f"Bearer {token}"}
    past = iso(now() - timedelta(hours=3))  # past the default 2-hour rescue window
    t = owner.post("/api/tasks", json={"title": "Call mum", "points": 20, "due": past}).json()
    assert t["overdue"]
    assert scheduler.tick(store)["penalized"] == 1
    assert scheduler.tick(store)["penalized"] == 0
    w = client.get("/api/v1/wallet", headers=h).json()
    assert w["balance"] == -10 and w["canSpend"] is False


def test_custom_penalty_and_zero(owner, store):
    past = iso(now() - timedelta(hours=3))  # past the default 2-hour rescue window
    owner.post("/api/tasks", json={"title": "x", "points": 20, "penalty": 0, "due": past})
    owner.post("/api/tasks", json={"title": "y", "points": 20, "penalty": 7, "due": past})
    scheduler.tick(store)
    assert balance(owner) == -7


def test_reminder(owner, store, ntfy_log):
    topic(owner, "me-topic")
    owner.post("/api/tasks", json={"title": "Soon", "points": 5, "due": iso(now() + timedelta(minutes=30))})
    owner.post("/api/tasks", json={"title": "Later", "points": 5, "due": iso(now() + timedelta(days=2))})
    assert scheduler.tick(store)["reminded"] == 1
    assert scheduler.tick(store)["reminded"] == 0
    assert [n["title"] for n in ntfy_log] == ["Due soon: Soon"]
    assert owner.get("/api/notifications").json()[0]["title"] == "Due soon: Soon"


def test_repeating_task_spawns_next_on_done_and_on_miss(owner, store):
    due = now() + timedelta(hours=2)
    t = owner.post("/api/tasks", json={"title": "Read", "points": 10, "due": iso(due), "repeat": "daily"}).json()
    owner.post(f"/api/tasks/{t['id']}/done")
    nxt = [x for x in owner.get("/api/tasks", params={"status": "open"}).json() if x["title"] == "Read"]
    assert len(nxt) == 1 and parse_time(nxt[0]["due"]) - parse_time(t["due"]) == timedelta(days=1)
    assert nxt[0]["series"] == t["id"]

    missed = owner.post("/api/tasks", json={"title": "Stretch", "points": 4, "due": iso(now() - timedelta(days=3, hours=1)),
                                            "repeat": "daily"}).json()
    scheduler.tick(store)
    scheduler.tick(store)
    open_ = [x for x in owner.get("/api/tasks", params={"status": "open"}).json() if x["title"] == "Stretch"]
    assert len(open_) == 2  # the missed one (penalized, still open) and one future occurrence
    assert {x["id"] for x in open_} >= {missed["id"]}
    assert all(parse_time(x["due"]) > now() for x in open_ if x["id"] != missed["id"])


def test_pairing_and_token_scope(owner, client):
    p = client.post("/api/v1/pair", json={"name": "Narrate"}).json()
    assert len(p["code"]) == 6
    assert owner.get("/api/apps").json()["pending"][0]["name"] == "Narrate"
    assert owner.post("/api/apps/approve", json={"code": "000000" if p["code"] != "000000" else "111111"}).status_code == 404
    owner.post("/api/apps/approve", json={"code": p["code"]})
    token = client.post(f"/api/v1/pair/{p['pairId']}/claim").json()["token"]
    assert client.post(f"/api/v1/pair/{p['pairId']}/claim").status_code == 410  # only once
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/me", headers=h).json()["name"] == "Narrate"
    assert client.get("/api/tasks", headers=h).status_code == 403  # app tokens can't touch tasks
    assert client.get("/api/v1/wallet").status_code == 401


def test_denied_pairing(owner, client):
    p = client.post("/api/v1/pair", json={"name": "Sketchy"}).json()
    owner.post("/api/apps/approve", json={"code": p["code"], "approve": False})
    assert client.post(f"/api/v1/pair/{p['pairId']}/claim").status_code == 403


def test_spend_idempotent_and_goes_negative(owner, client):
    t = owner.post("/api/tasks", json={"title": "x", "points": 1}).json()
    owner.post(f"/api/tasks/{t['id']}/done")
    token = pair_app(owner, client)
    h = {"Authorization": f"Bearer {token}"}
    batch = [{"points": 0.33, "item": "listening", "idem_key": "k1", "device": "phone"},
             {"points": 0.34, "item": "listening", "idem_key": "k2", "at": iso(now() - timedelta(hours=3))}]
    r = client.post("/api/v1/spend", headers=h, json={"spends": batch}).json()
    assert r["recorded"] == 2 and r["balance"] == 0.33
    r = client.post("/api/v1/spend", headers=h, json={"spends": batch}).json()
    assert r["recorded"] == 0 and r["balance"] == 0.33
    r = client.post("/api/v1/spend", headers=h, json={"spends": [{"points": 2, "idem_key": "k3"}]}).json()
    assert r["balance"] == -1.67 and r["canSpend"] is False  # offline debt is still recorded
    assert client.post("/api/v1/spend", headers=h, json={"spends": [{"points": -1, "idem_key": "z"}]}).status_code == 400
    assert client.post("/api/v1/spend", headers=h, json={"spends": [{"points": 1}]}).status_code == 400
    apps_ = owner.get("/api/apps").json()["apps"]
    assert apps_[0]["spent"] == 2.67


def test_revoked_app_cannot_spend(owner, client):
    token = pair_app(owner, client)
    app_id = owner.get("/api/apps").json()["apps"][0]["id"]
    owner.delete(f"/api/apps/{app_id}")
    assert client.get("/api/v1/wallet", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_partner_adjust_and_owner_cannot(owner, partner):
    assert owner.post("/api/ledger/adjust", json={"points": 50, "note": "gift"}).status_code == 403
    assert partner.post("/api/ledger/adjust", json={"points": -5, "note": "skipped gym"}).json()["balance"] == -5


def test_settings_personal_and_server(owner, partner):
    # each member has their own reminders, timezone and topic; the server's settings are the admin's
    s = owner.patch("/api/settings", json={"ntfyOwnerTopic": "abc", "reminderMinutes": 30, "ntfyToken": "tk"}).json()
    assert s["ntfyOwnerTopic"] == "abc" and s["ntfyTopic"] == "abc" and s["reminderMinutes"] == 30
    assert "vapidPrivatePem" not in s
    assert owner.patch("/api/settings", json={"vapidPrivatePem": "x"}).status_code == 400
    p = partner.get("/api/settings").json()
    assert p["reminderMinutes"] is None and p["ntfyTopic"] is None and p["ntfyToken"] is None  # the token is secret
    assert partner.patch("/api/settings", json={"ntfyServer": "https://x"}).status_code == 403
    assert partner.patch("/api/settings", json={"reminderMinutes": 5}).json()["reminderMinutes"] == 5
    assert owner.get("/api/settings").json()["reminderMinutes"] == 30
    # from before members: the admin sets their reviewer's topic as the partner's
    assert owner.patch("/api/settings", json={"ntfyPartnerTopic": "pal-t"}).json()["ntfyPartnerTopic"] == "pal-t"
    assert partner.get("/api/settings").json()["ntfyTopic"] == "pal-t"


def test_push_key_and_subscribe(owner):
    key = owner.get("/api/push/key").json()["key"]
    assert len(key) == 87  # 65 bytes, base64url without padding
    assert owner.get("/api/push/key").json()["key"] == key
    sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "x", "auth": "y"}}
    assert owner.post("/api/push/subscribe", json=sub).status_code == 200


def test_edit_only_open(owner):
    t = owner.post("/api/tasks", json={"title": "x", "points": 5}).json()
    assert owner.patch(f"/api/tasks/{t['id']}", json={"points": 8, "tags": ["a"]}).json()["points"] == 8
    owner.post(f"/api/tasks/{t['id']}/done")
    assert owner.patch(f"/api/tasks/{t['id']}", json={"points": 80}).status_code == 409
    owner.delete(f"/api/tasks/{t['id']}")  # has ledger entries: archived, not deleted
    assert owner.get(f"/api/tasks/{t['id']}").json()["status"] == "archived"


def test_repeats_use_the_saved_timezone(owner):
    assert owner.patch("/api/settings", json={"timezone": "Mars/Olympus"}).status_code == 400
    assert owner.patch("/api/settings", json={"timezone": "America/Denver"}).json()["timezone"] == "America/Denver"
    due = (now() + timedelta(days=1)).replace(hour=1, minute=0, second=0)  # 6pm or 7pm Denver the day before
    t = owner.post("/api/tasks", json={"title": "Bins", "points": 10, "due": iso(due), "repeat": "daily"}).json()
    owner.post(f"/api/tasks/{t['id']}/done")
    nxt = [x for x in owner.get("/api/tasks?status=open").json() if x["id"] != t["id"]][0]
    local = parse_time(nxt["due"]).astimezone(ZoneInfo("America/Denver"))
    assert local.hour == parse_time(t["due"]).astimezone(ZoneInfo("America/Denver")).hour
