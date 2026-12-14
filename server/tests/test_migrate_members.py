"""Opening a one-owner, one-partner database (schema 2) with the members code loses nothing: the owner becomes the
admin and keeps every row, and the partner becomes their reviewer, then (migrations._partners) their accountability
partner. Nothing waits on the partner any more: a check-off awaiting review counts as finished, and pending change
requests are cancelled."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from bounty import auth, migrations, offers
from bounty.app import create_app
from bounty.db import Store, iso, now

OLD = 2  # the schema before members
D = timedelta(days=1)


def t(delta: timedelta) -> str:
    return iso(now() + delta)


def build_old(path) -> dict:
    """A busy pre-members database, written with that schema's SQL. Returns the tokens it holds."""
    steps, latest = migrations.STEPS, migrations.LATEST
    migrations.STEPS, migrations.LATEST = steps[:OLD], OLD
    try:
        s = Store(path)
    finally:
        migrations.STEPS, migrations.LATEST = steps, latest
    assert migrations.version(s.conn) == OLD
    tok = {"owner": "bty_usr_owner", "partner": "bty_usr_partner", "app": "bty_app_narrate", "invite": "bty_inv_sam"}
    q = s.conn.execute
    q("INSERT INTO users (id, name, role, pw_hash, created) VALUES (1, 'me', 'owner', ?, 'then')",
      (auth.hash_password("owner-pass"),))
    q("INSERT INTO users (id, name, role, pw_hash, created) VALUES (2, 'pal', 'partner', ?, 'then')",
      (auth.hash_password("partner-pass"),))
    for uid, name in ((1, "owner"), (2, "partner")):
        q("INSERT INTO sessions (token_hash, user_id, label, created) VALUES (?, ?, 'web', 'then')",
          (auth.token_hash(tok[name]), uid))
    q("INSERT INTO push_subs (endpoint, user_id, sub, created) VALUES ('https://push/p', 2, '{}', 'then')")

    def task(id_, title, status, pts, *, due=None, rrule=None, series=None, done=None, penalized=0, spawned=0,
             by=1, offered=None, created=None):
        q("INSERT INTO tasks (id, title, points, penalty, tags, due, rrule, status, created, created_by, done_at,"
          " reviewed_at, penalized, spawned, series, offered_by, project)"
          " VALUES (?, ?, ?, ?, '[\"home\"]', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'House')",
          (id_, title, pts, pts // 2, due, rrule, status, created or t(-30 * D), by, done,
           done if status in ("approved", "rejected") else None, penalized, spawned, series, offered))

    # a daily habit: hit, hit, miss, rejected, hit, and the next one open
    task(1, "Read", "approved", 1000, due=t(-5 * D), rrule="daily", done=t(-5 * D - timedelta(hours=1)), spawned=1)
    task(2, "Read", "approved", 1000, due=t(-4 * D), rrule="daily", series=1, done=t(-4 * D - timedelta(hours=1)),
         spawned=1)
    task(3, "Read", "open", 1000, due=t(-3 * D), rrule="daily", series=1, penalized=1, spawned=1)
    task(4, "Read", "rejected", 1000, due=t(-2 * D), rrule="daily", series=1, done=t(-2 * D - timedelta(hours=1)),
         spawned=1)
    task(5, "Read", "approved", 1000, due=t(-1 * D), rrule="daily", series=1, done=t(-1 * D - timedelta(hours=1)),
         spawned=1)
    task(6, "Read", "open", 1000, due=t(+1 * D), rrule="daily", series=1)
    task(7, "Taxes", "done", 4000, due=t(2 * D), done=t(-timedelta(hours=1)))  # awaiting the partner's review
    task(8, "Old thing", "archived", 500)
    task(9, "Dishes", "open", 2000, due=t(3 * D), by=2)  # the partner made it
    task(10, "Walk the dog", "open", 1500, due=t(4 * D), by=2, offered="pal")  # an accepted offer
    task(11, "Inbox filed", "open", 300)
    entries = [  # (kind, points, task, app, idem)
        ("earn", 1000, 1, None, None), ("earn", 1000, 2, None, None), ("penalty", -500, 3, None, "penalty:3"),
        ("earn", 1000, 4, None, None), ("revoke", -1000, 4, None, None), ("earn", 1000, 5, None, None),
        ("earn", 4000, 7, None, None), ("earn", 500, 8, None, None), ("adjust", 250, None, None, None),
        ("adjust", -100, None, None, None), ("spend", -37, None, 1, "app1:a"), ("spend", -263, None, 1, "app1:b"),
    ]
    q("INSERT INTO apps (id, name, token_hash, created, last_seen) VALUES (1, 'Narrate', ?, 'then', 'then')",
      (auth.token_hash(tok["app"]),))
    q("INSERT INTO apps (id, name, token_hash, created, revoked) VALUES (2, 'Old', 'x', 'then', 1)")
    for i, (kind, pts, task_id, app_id, key) in enumerate(entries):
        q("INSERT INTO entries (kind, points, task_id, app_id, item, note, idem_key, at, recorded)"
          " VALUES (?, ?, ?, ?, 'item', ?, ?, ?, ?)", (kind, pts, task_id, app_id, f"n{i}", key, t(-D), t(-D)))
    q("INSERT INTO pairs (id, name, code, created, status, app_id) VALUES ('p1', 'Narrate', '111111', 'then', 'claimed', 1)")
    q("INSERT INTO pairs (id, name, code, created, status) VALUES ('p2', 'New', '222222', ?, 'pending')", (iso(),))
    q("INSERT INTO invites (id, label, token_hash, created) VALUES (1, 'Sam', ?, 'then')", (offers._hash(tok["invite"]),))
    q("INSERT INTO invites (id, label, token_hash, created, revoked) VALUES (2, 'Gone', 'y', 'then', 1)")
    for id_, frm, uid, inv, status, task_id in ((1, "pal", 2, None, "pending", None), (2, "pal", 2, None, "accepted", 10),
                                                (3, "Sam", None, 1, "pending", None), (4, "Sam", None, 1, "declined", None)):
        q("INSERT INTO offers (id, from_name, from_user_id, invite_id, title, points, penalty, status, task_id, created)"
          " VALUES (?, ?, ?, ?, ?, 1000, ?, ?, ?, 'then')", (id_, frm, uid, inv, f"offer {id_}", 400 if uid else 0,
                                                              status, task_id))
    q("INSERT INTO inbox (id, text, status, created) VALUES (1, 'call mum', 'open', 'then')")
    q("INSERT INTO inbox (id, text, status, task_id, created) VALUES (2, 'Inbox filed 3p', 'filed', 11, 'then')")
    q("INSERT INTO inbox (id, text, status, created) VALUES (3, 'nah', 'discarded', 'then')")
    q("INSERT INTO changes (id, task_id, title, kind, payload, summary, status, created)"
      " VALUES (1, 9, 'Dishes', 'edit', ?, 'penalty 10 → 0', 'pending', 'then')", (json.dumps({"penalty": 0}),))
    q("INSERT INTO changes (id, task_id, title, kind, summary, status, created)"
      " VALUES (2, 9, 'Dishes', 'delete', 'delete the task', 'denied', 'then')")
    for i, role in enumerate(["owner", "partner", "owner", "partner", "owner"], 1):
        q("INSERT INTO notifications (id, role, title, at) VALUES (?, ?, ?, 'then')", (i, role, f"{role} {i}"))
    for k, v in (("timezone", "America/Denver"), ("reminderMinutes", 45), ("ntfyOwnerTopic", "me-topic"),
                 ("ntfyPartnerTopic", "pal-topic"), ("ntfyServer", "https://ntfy.example"), ("publicUrl", "http://nas")):
        s.set_setting(k, v)
    s.conn.close()
    return tok


def snapshot(path) -> dict:
    """What the data says, read straight from the file."""
    import sqlite3

    c = sqlite3.connect(path)
    out = {
        "balance": c.execute("SELECT SUM(points) FROM entries").fetchone()[0],
        "entries": c.execute("SELECT id, kind, points, task_id, app_id, note, idem_key FROM entries ORDER BY id").fetchall(),
        "tasks": c.execute("SELECT id, title, status, points, penalty, due, rrule, series, created_by, done_at,"
                           " penalized FROM tasks ORDER BY id").fetchall(),
        "offers": c.execute("SELECT id, status, from_user_id, invite_id, penalty FROM offers ORDER BY id").fetchall(),
        "inbox": c.execute("SELECT id, status, task_id FROM inbox ORDER BY id").fetchall(),
        "changes": c.execute("SELECT id, status, task_id FROM changes ORDER BY id").fetchall(),
        "users": c.execute("SELECT id, name, pw_hash FROM users ORDER BY id").fetchall(),
        "sessions": c.execute("SELECT count(*) FROM sessions").fetchone()[0],
    }
    c.close()
    return out


@pytest.fixture
def migrated(tmp_path):
    path = tmp_path / "old.db"
    tok = build_old(path)
    before = snapshot(path)
    app = create_app(path, run_scheduler=False)
    as_ = lambda who: TestClient(app, headers={"Authorization": f"Bearer {tok[who]}"})  # noqa: E731
    return {"path": path, "tok": tok, "before": before, "app": app, "owner": as_("owner"), "partner": as_("partner"),
            "client": TestClient(app)}


def test_nothing_is_lost(migrated):
    m, b = migrated, migrated["before"]
    store: Store = m["app"].state.store
    assert migrations.version(store.conn) == migrations.LATEST
    assert store.all("PRAGMA foreign_key_check") == []
    after = snapshot(m["path"])
    for k in ("balance", "entries", "offers", "inbox", "users", "sessions"):
        assert after[k] == b[k], k  # same ids, same rows; the sessions didn't cascade away when users was rebuilt
    # the same tasks and requests, with nothing left waiting on anyone
    assert after["tasks"] == [(*r[:2], "approved" if r[2] == "done" else r[2], *r[3:]) for r in b["tasks"]]
    assert after["changes"] == [(i, "cancelled" if st == "pending" else st, t) for i, st, t in b["changes"]]
    # every row now belongs to the old owner
    for table in migrations.OWNED:
        assert store.one(f"SELECT COUNT(*) AS n FROM {table} WHERE user_id IS NOT 1")["n"] == 0, table
    assert [(r["id"], r["user_id"]) for r in store.all("SELECT id, user_id FROM pairs ORDER BY id")] == [("p1", 1), ("p2", None)]


def test_people_become_an_admin_and_their_partner(migrated):
    owner, partner = migrated["owner"], migrated["partner"]
    me = owner.get("/api/me").json()
    assert me["user"] == {"id": 1, "name": "me", "role": "admin"} and me["isAdmin"] is True
    assert me["hasPartner"] is True and me["partner"] == {"id": 2, "name": "pal"} and me["partnerOf"] == []
    pal = partner.get("/api/me").json()
    assert pal["user"]["role"] == "member" and pal["partner"] is None and pal["partnerOf"] == [{"id": 1, "name": "me"}]
    # pal had offered me tasks, so pal is in my contacts
    assert [c["name"] for c in owner.get("/api/contacts").json()] == ["pal"]
    # passwords still work
    assert migrated["client"].post("/api/login", json={"name": "pal", "password": "partner-pass"}).status_code == 200


def test_wallet_history_tasks_and_streaks_are_the_same(migrated):
    owner, partner, b = migrated["owner"], migrated["partner"], migrated["before"]
    w = owner.get("/api/wallet").json()
    assert w["balance"] == b["balance"] / 100 and w["pending"] == 0  # the task awaiting review is finished
    assert partner.get("/api/wallet", params={"member": 1}).status_code == 403
    assert partner.get("/api/wallet").json()["balance"] == 0  # the partner's own, new wallet
    hist = owner.get("/api/ledger").json()
    assert [(e["id"], e["kind"], round(e["points"] * 100)) for e in hist] == [(e[0], e[1], e[2]) for e in reversed(b["entries"])]
    assert {e["app"]["name"] for e in hist if e["app"]} == {"Narrate"}
    ts = owner.get("/api/tasks", params={"limit": 1000}).json()
    assert sorted(x["id"] for x in ts) == [1, 2, 3, 4, 5, 6, 7, 9, 10, 11]  # all but the archived one
    assert owner.get("/api/tasks", params={"status": "archived"}).json()[0]["id"] == 8
    assert owner.get("/api/facets").json() == {"projects": ["House"], "tags": ["home"]}
    [s] = owner.get("/api/streaks").json()
    assert s["outcomes"] == ["hit", "hit", "miss", "rejected", "hit"] and (s["current"], s["best"]) == (1, 2)
    assert s["next"]["taskId"] == 6
    assert partner.get("/api/streaks", params={"member": 1}).status_code == 403


def test_nothing_waits_on_the_partner(migrated):
    owner, partner = migrated["owner"], migrated["partner"]
    assert partner.get("/api/review").status_code == 404
    assert partner.get("/api/summary").json()["counts"]["needsYou"] == 0
    assert owner.get("/api/tasks/7").json()["status"] == "approved"
    assert owner.post("/api/tasks/7/undo").status_code == 200  # the owner's own to undo now
    assert owner.get("/api/tasks/9").json()["penalty"] == 10  # the pending request was cancelled, not applied
    assert partner.get("/api/partner/failures").json()["members"][0]["failures"] == []  # none before partners


def test_offers_invites_inbox_and_apps_keep_belonging_to_the_owner(migrated):
    owner, partner, client, tok = migrated["owner"], migrated["partner"], migrated["client"], migrated["tok"]
    assert sorted(o["id"] for o in owner.get("/api/offers").json()) == [1, 2, 3, 4]
    assert sorted(o["id"] for o in partner.get("/api/offers").json()) == [1, 2]  # the ones the partner sent
    o = owner.post("/api/offers/1/accept").json()
    assert o["task"]["penalty"] == 4 and o["task"]["userId"] == 1
    assert partner.post("/api/offers/3/withdraw").status_code == 404  # a guest's offer: not pal's to see
    assert client.get(f"/api/inbox/{tok['invite']}").json() == {"label": "Sam", "owner": "me"}
    assert client.post(f"/api/inbox/{tok['invite']}", json={"name": "Sam", "title": "x", "points": 1}).json()["toUserId"] == 1
    assert [i["label"] for i in owner.get("/api/invites").json()] == ["Gone", "Sam"]
    assert [i["text"] for i in owner.get("/api/capture").json()] == ["call mum"]
    assert [i["id"] for i in owner.get("/api/capture", params={"status": "filed"}).json()] == [2]
    apps = owner.get("/api/apps").json()
    assert [(a["name"], a["spent"], a["revoked"]) for a in apps["apps"]] == [("Narrate", 3, False), ("Old", 0, True)]
    assert [p["code"] for p in apps["pending"]] == ["222222"]
    h = {"Authorization": f"Bearer {tok['app']}"}
    assert client.get("/api/v1/me", headers=h).json() == {"id": 1, "name": "Narrate"}
    assert client.get("/api/v1/wallet", headers=h).json()["balance"] == owner.get("/api/wallet").json()["balance"]


def test_notifications_and_settings_go_to_the_right_person(migrated):
    owner, partner = migrated["owner"], migrated["partner"]
    assert [n["title"] for n in owner.get("/api/notifications").json()] == ["owner 5", "owner 3", "owner 1"]
    assert [n["title"] for n in partner.get("/api/notifications").json()] == ["partner 4", "partner 2"]
    s = owner.get("/api/settings").json()
    assert (s["timezone"], s["reminderMinutes"], s["ntfyTopic"]) == ("America/Denver", 45, "me-topic")
    assert (s["ntfyServer"], s["publicUrl"]) == ("https://ntfy.example", "http://nas")
    p = partner.get("/api/settings").json()
    assert (p["timezone"], p["reminderMinutes"], p["ntfyTopic"]) == ("America/Denver", None, "pal-topic")
