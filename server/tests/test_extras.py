"""Comments, attachments and the activity log: access, files on disk, and what gets recorded."""

import hashlib
import sqlite3

import pytest
from fastapi.testclient import TestClient

from bounty import attachments
from conftest import member, pair_app, uid


@pytest.fixture(autouse=True)
def _files_next_to_db(monkeypatch):
    monkeypatch.delenv("BOUNTY_FILES_DIR", raising=False)


@pytest.fixture
def people(app, owner, partner):
    """me (the admin, reviewed by pal), pal, and bob (unrelated)."""
    return owner, partner, member(app, owner, "bob")


def task(c, title="Kitchen", **kw):
    r = c.post("/api/tasks", json={"title": title, "points": 10, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def upload(c, task_id, data=b"hello", name="note.txt", mime="text/plain", **params):
    return c.post(f"/api/tasks/{task_id}/attachments", params={"name": name, **params}, content=data,
                  headers={"Content-Type": mime})


def test_comments_between_a_member_and_their_reviewer(people, ntfy_log):
    me, pal, bob = people
    t = task(me)
    c = me.post(f"/api/tasks/{t['id']}/comments", json={"body": "Done the floor, not the oven"}).json()
    assert c["author"] == "me" and c["userId"] == uid(me)
    r = pal.post(f"/api/tasks/{t['id']}/comments", json={"body": "Oven too, please"})
    assert r.status_code == 200 and r.json()["userId"] == uid(me) and r.json()["authorId"] == uid(pal)
    assert [x["body"] for x in me.get(f"/api/tasks/{t['id']}/comments").json()] == \
        ["Done the floor, not the oven", "Oven too, please"]
    # only the author edits or deletes
    assert pal.patch(f"/api/comments/{c['id']}", json={"body": "x"}).status_code == 403
    assert pal.delete(f"/api/comments/{c['id']}").status_code == 403
    e = me.patch(f"/api/comments/{c['id']}", json={"body": "Floor done"}).json()
    assert e["body"] == "Floor done" and e["edited"]
    assert me.post(f"/api/tasks/{t['id']}/comments", json={"body": "   "}).status_code == 400
    assert me.delete(f"/api/comments/{c['id']}").status_code == 200
    assert len(me.get(f"/api/tasks/{t['id']}/comments").json()) == 1


def test_wallets_stay_separate(app, people, client):
    me, pal, bob = people
    t = task(me)
    c = me.post(f"/api/tasks/{t['id']}/comments", json={"body": "private"}).json()
    a = upload(me, t["id"]).json()
    for path in (f"/api/tasks/{t['id']}/comments", f"/api/tasks/{t['id']}/attachments", f"/api/attachments/{a['id']}",
                 f"/api/attachments/{a['id']}/info", f"/api/tasks/{t['id']}/activity", f"/api/activity?task={t['id']}"):
        assert bob.get(path).status_code == 404, path
        assert pal.get(path).status_code == 200, path  # the reviewer of me
    assert bob.post(f"/api/tasks/{t['id']}/comments", json={"body": "hi"}).status_code == 404
    assert upload(bob, t["id"]).status_code == 404
    assert bob.patch(f"/api/comments/{c['id']}", json={"body": "x"}).status_code == 404
    assert bob.delete(f"/api/attachments/{a['id']}").status_code == 404
    assert bob.get("/api/activity", params={"member": uid(me)}).status_code == 403
    assert bob.get("/api/activity").json() == []
    assert pal.get("/api/activity", params={"member": uid(me)}).json()
    # no login, an app token: nothing
    assert client.get(f"/api/attachments/{a['id']}").status_code == 401
    app_token = pair_app(me, client)
    r = TestClient(app).get(f"/api/attachments/{a['id']}", headers={"Authorization": f"Bearer {app_token}"})
    assert r.status_code == 403


def test_download_headers_keep_uploads_from_running(people):
    me, pal, _ = people
    t = task(me)
    html = upload(me, t["id"], b"<script>alert(1)</script>", "x.html", "text/html").json()
    r = pal.get(html["url"])
    assert r.status_code == 200 and r.content == b"<script>alert(1)</script>"
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith('attachment; filename="x.html"')
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in r.headers["content-security-policy"]
    svg = upload(me, t["id"], b"<svg onload='alert(1)'/>", "a.svg", "image/svg+xml").json()
    assert svg["mime"] == "image/svg+xml" and me.get(svg["url"]).headers["content-type"] == "application/octet-stream"
    png = upload(me, t["id"], b"\x89PNG....", "p.png", "image/png").json()
    assert me.get(png["url"]).headers["content-type"] == "image/png"
    odd = upload(me, t["id"], b"x", 'na"me\r\n.txt', "text/plain").json()
    assert odd["name"] == "name.txt"
    assert "\r" not in me.get(odd["url"]).headers["content-disposition"]


def test_a_path_in_the_name_is_only_a_name(people, tmp_path):
    me, _, _ = people
    t = task(me)
    for evil in ("../../evil.txt", "..\\..\\evil.txt", "/etc/evil.txt", "..", ""):
        r = upload(me, t["id"], b"payload " + evil.encode(), evil)
        assert r.status_code == 200, r.text
        assert r.json()["name"] in ("evil.txt", "file")
    assert not (tmp_path.parent / "evil.txt").exists() and not (tmp_path / "evil.txt").exists()
    stored = [p for p in (tmp_path / "files").rglob("*") if p.is_file()]
    assert len(stored) == 5 and all(len(p.name) == 64 and p.parent.parent == tmp_path / "files" for p in stored)


def test_upload_cap(people):
    me, pal, _ = people
    t = task(me)
    assert me.get("/api/attachments/limits").json()["maxMB"] == 100
    assert pal.patch("/api/attachments/limits", json={"maxMB": 1}).status_code == 403
    assert me.patch("/api/attachments/limits", json={"maxMB": 0}).status_code == 400
    assert me.patch("/api/attachments/limits", json={"maxMB": 1}).json()["maxBytes"] == 1048576
    assert upload(me, t["id"], b"x" * 1048576).status_code == 200
    r = upload(me, t["id"], b"x" * 1048577)
    assert r.status_code == 413 and "1 MB" in r.json()["detail"]
    assert upload(me, t["id"], b"").status_code == 400
    assert len(me.get(f"/api/tasks/{t['id']}/attachments").json()) == 1


def test_files_are_shared_by_content_and_removed_with_the_last_row(people, store, tmp_path):
    me, pal, _ = people
    t = task(me)
    a = upload(me, t["id"], b"same bytes").json()
    b = upload(pal, t["id"], b"same bytes", "copy.txt").json()
    sha = hashlib.sha256(b"same bytes").hexdigest()
    path = tmp_path / "files" / sha[:2] / sha
    assert a["sha256"] == b["sha256"] == sha and path.is_file()
    assert me.delete(f"/api/attachments/{b['id']}").status_code == 403  # pal attached it
    assert pal.delete(f"/api/attachments/{b['id']}").status_code == 200
    assert path.is_file()
    assert me.delete(f"/api/attachments/{a['id']}").status_code == 200
    assert not path.exists()
    # deleting the task (or the comment a file is on) takes its files with it
    c = me.post(f"/api/tasks/{t['id']}/comments", json={"body": "see photo"}).json()
    on_comment = upload(me, t["id"], b"photo", "p.jpg", "image/jpeg", comment=c["id"]).json()
    assert me.get(f"/api/tasks/{t['id']}/comments").json()[0]["attachments"][0]["id"] == on_comment["id"]
    assert me.delete(f"/api/comments/{c['id']}").status_code == 200
    assert me.get(f"/api/tasks/{t['id']}/attachments").json() == []
    upload(me, t["id"], b"kept until the task goes")
    assert me.delete(f"/api/tasks/{t['id']}").json()["deleted"]
    attachments.sweep(store)
    assert [p for p in (tmp_path / "files").rglob("*") if p.is_file()] == []
    assert upload(me, 999, b"x").status_code == 404
    assert upload(me, task(me)["id"], b"x", comment=c["id"]).status_code == 404


def kinds(c, **params):
    return [(e["kind"], e["actor"]) for e in reversed(c.get("/api/activity", params=params).json())]


def test_activity_records_the_lifecycle(people):
    me, pal, _ = people
    t = task(me, due="2030-01-01T10:00:00Z")
    me.patch(f"/api/tasks/{t['id']}", json={"title": "Kitchen and oven", "notes": "", "points": 12})
    me.post(f"/api/tasks/{t['id']}/done")
    me.post(f"/api/tasks/{t['id']}/undo")
    me.post(f"/api/tasks/{t['id']}/done")
    pal.post(f"/api/tasks/{t['id']}/reject", json={"note": "oven is dirty"})
    pal.post(f"/api/tasks/{t['id']}/comments", json={"body": "look again"})
    upload(me, t["id"])
    u = task(me, "Bins")
    pal.post(f"/api/tasks/{u['id']}/approve")  # not done: refused, nothing recorded
    me.post(f"/api/tasks/{u['id']}/done")
    pal.post(f"/api/tasks/{u['id']}/approve", json={"note": "thanks"})
    v = task(pal, "For me", member=None)  # pal's own: not in me's log
    d = task(me, "Typo")
    me.delete(f"/api/tasks/{d['id']}")
    assert kinds(me) == [
        ("created", "me"), ("updated", "me"), ("completed", "me"), ("reopened", "me"), ("completed", "me"),
        ("rejected", "pal"), ("commented", "pal"), ("attached", "me"),
        ("created", "me"), ("completed", "me"), ("approved", "pal"), ("created", "me"), ("deleted", "me")]
    log = me.get("/api/activity").json()
    assert log[0]["data"] == {"title": "Typo", "archived": False} and log[0]["taskId"] == d["id"]
    updated = next(e for e in log if e["kind"] == "updated")
    assert updated["data"]["fields"] == ["title", "points"] and updated["data"]["title"] == "Kitchen and oven"
    assert next(e for e in log if e["kind"] == "rejected")["data"]["note"] == "oven is dirty"
    assert kinds(pal) == [("created", "pal")] and v
    # one task's history, also after it's gone; paging
    assert [k for k, _ in kinds(me, task=u["id"])] == ["created", "completed", "approved"]
    assert [e["kind"] for e in me.get(f"/api/tasks/{d['id']}/activity").json()] == ["deleted", "created"]
    first = me.get("/api/activity", params={"limit": 2}).json()
    rest = me.get("/api/activity", params={"limit": 50, "before": first[-1]["id"]}).json()
    assert len(first) == 2 and len(first) + len(rest) == len(log) and rest[0]["id"] < first[-1]["id"]


def test_activity_records_change_requests_and_reviewer_decisions(people, store):
    me, pal, _ = people
    t = task(me, due="2030-01-01T10:00:00Z", penalty=5)
    store.run("UPDATE tasks SET created = '2020-01-01T00:00:00+00:00' WHERE id = ?", t["id"])  # past the grace
    r = me.patch(f"/api/tasks/{t['id']}", json={"penalty": 1, "title": "Renamed"}).json()
    assert r["change"]
    pal.post(f"/api/changes/{r['change']['id']}/approve")
    ch = me.delete(f"/api/tasks/{t['id']}").json()["change"]
    pal.post(f"/api/changes/{ch['id']}/approve")
    assert kinds(me, task=t["id"]) == [("created", "me"), ("updated", "me"), ("change_requested", "me"),
                                       ("updated", "pal"), ("change_requested", "me"), ("deleted", "pal")]


def test_activity_is_append_only(people, store):
    me, _, _ = people
    task(me)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.run("DELETE FROM activity")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.run("UPDATE activity SET kind = 'x'")
    assert store.one("SELECT COUNT(*) AS n FROM activity")["n"] == 1


def test_export_lists_comments_attachments_and_activity(people):
    me, pal, bob = people
    t = task(me)
    pal.post(f"/api/tasks/{t['id']}/comments", json={"body": "nice"})
    upload(me, t["id"], b"abc", "a.txt")
    doc = me.get("/api/export").json()
    assert [c["body"] for c in doc["comments"]] == ["nice"]
    assert doc["attachments"][0]["name"] == "a.txt" and doc["attachments"][0]["size"] == 3
    assert "path" not in doc["attachments"][0]
    assert {e["kind"] for e in doc["activity"]} == {"created", "commented", "attached"}
    other = bob.get("/api/export").json()
    assert other["comments"] == other["attachments"] == other["activity"] == []


def test_a_removed_reviewer_leaves_their_comments(app, owner):
    sam = member(app, owner, "sam", reviewer="me")
    t = task(sam)
    owner.post(f"/api/tasks/{t['id']}/comments", json={"body": "from me"})
    rev = member(app, owner, "rev")
    assert rev.get("/api/me").status_code == 200
    sam.put("/api/reviewer", json={"reviewer": "rev"})
    rev.post(f"/api/tasks/{t['id']}/comments", json={"body": "from rev"})
    sam.put("/api/reviewer", json={"reviewer": "me"})
    assert owner.delete(f"/api/members/{uid(rev)}").status_code == 200
    cs = sam.get(f"/api/tasks/{t['id']}/comments").json()
    assert [(c["body"], c["author"]) for c in cs] == [("from me", "me"), ("from rev", None)]
