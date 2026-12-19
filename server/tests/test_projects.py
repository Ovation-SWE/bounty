"""The task model: projects, sections, labels, sub-tasks, priority, scheduled time, duration and order."""

import json
import sqlite3
from datetime import UTC, datetime

import pytest

from bounty import calendar_feed, migrations, quick
from bounty.db import Store
from conftest import member, uid

from test_cli import run  # noqa: F401  (the CLI fixture)


def add(c, **kw):
    r = c.post("/api/tasks", json={"title": kw.pop("title", "T"), "points": kw.pop("points", 5), **kw})
    assert r.status_code == 200, r.text
    return r.json()


def projects(c, **params):
    return {p["name"]: p for p in c.get("/api/projects", params=params).json()}


# --- migration ------------------------------------------------------------------------------------------

def test_an_old_database_gets_projects_and_labels_from_its_text(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    with monkeypatch.context() as m:  # a database as the previous release left it
        m.setattr(migrations, "STEPS", migrations.STEPS[:4])
        m.setattr(migrations, "LATEST", 4)
        s = Store(path)
        s.run("INSERT INTO users (id, name, role, pw_hash, created) VALUES (1, 'me', 'admin', 'x', 'now')")
        s.run("INSERT INTO users (id, name, role, pw_hash, created) VALUES (2, 'pal', 'member', 'x', 'now')")
        for user, title, project, tags in ((1, "a", "Home", ["x", "y"]), (1, "b", "Home", ["y"]), (1, "c", "", []),
                                           (2, "d", "Home", ["x"]), (1, "e", "Work", [])):
            s.run("INSERT INTO tasks (user_id, title, points, project, tags, created) VALUES (?, ?, 100, ?, ?, 'now')",
                  user, title, project, json.dumps(tags))
        s.conn.close()
    s = Store(path)
    assert migrations.version(s.conn) == migrations.LATEST
    ps = s.all("SELECT user_id, name FROM projects ORDER BY user_id, name")
    assert [tuple(r) for r in ps] == [(1, "Home"), (1, "Work"), (2, "Home")]  # one per member and name
    t = {r["title"]: r for r in s.all("SELECT * FROM tasks")}
    assert t["a"]["project_id"] == t["b"]["project_id"] != t["d"]["project_id"]
    assert t["c"]["project_id"] is None and t["c"]["priority"] == 4 and t["a"]["position"] == t["a"]["id"]
    labels = {(r["user_id"], r["name"]) for r in s.all("SELECT * FROM labels")}
    assert labels == {(1, "x"), (1, "y"), (2, "x")}
    got = s.all("SELECT t.title, l.name FROM task_labels tl JOIN tasks t ON t.id = tl.task_id"
                " JOIN labels l ON l.id = tl.label_id ORDER BY t.title, l.name")
    assert [tuple(r) for r in got] == [("a", "x"), ("a", "y"), ("b", "y"), ("d", "x")]
    assert all(r["user_id"] == s.one("SELECT user_id FROM labels WHERE id = ?", r["label_id"])["user_id"]
               for r in s.all("SELECT t.user_id, tl.label_id FROM task_labels tl JOIN tasks t ON t.id = tl.task_id"))


def test_old_fields_still_work(owner):
    t = add(owner, title="Old style", project="Home", tags=["errand", "#quick"])
    assert (t["project"], t["tags"], t["labels"]) == ("Home", ["errand", "quick"], ["errand", "quick"])
    assert t["projectId"] == projects(owner)["Home"]["id"]
    assert [x["title"] for x in owner.get("/api/tasks", params={"tag": "errand"}).json()] == ["Old style"]
    assert [x["title"] for x in owner.get("/api/tasks", params={"project": "Home"}).json()] == ["Old style"]
    assert owner.get("/api/facets").json() == {"projects": ["Home"], "tags": ["errand", "quick"]}
    # a name that differs only in case finds the same project and label
    t2 = add(owner, title="Again", project="home", tags=["ERRAND"])
    assert (t2["project"], t2["projectId"], t2["tags"]) == ("Home", t["projectId"], ["errand"])


# --- projects and sections ---------------------------------------------------------------------------------

def test_projects_nest_rename_archive_and_delete(owner):
    home = owner.post("/api/projects", json={"name": "Home", "color": "green"}).json()
    kitchen = owner.post("/api/projects", json={"name": "Kitchen", "parentId": home["id"], "favorite": True}).json()
    assert owner.post("/api/projects", json={"name": "home"}).status_code == 409
    assert owner.post("/api/projects", json={"name": "X", "color": "<b>"}).status_code == 400
    assert owner.patch(f"/api/projects/{home['id']}", json={"parentId": kitchen["id"]}).status_code == 400  # a loop
    assert [p["name"] for p in owner.get("/api/projects").json()] == ["Kitchen", "Home"]  # favorites first
    t = add(owner, projectId=kitchen["id"])
    owner.patch(f"/api/projects/{kitchen['id']}", json={"name": "Cooking"})
    assert owner.get(f"/api/tasks/{t['id']}").json()["project"] == "Cooking"
    r = owner.patch(f"/api/projects/{kitchen['id']}", json={"archived": True})
    assert r.status_code == 409 and "open tasks" in r.json()["detail"]
    r = owner.delete(f"/api/projects/{home['id']}").json()
    assert r["tasks"] == 0
    assert projects(owner)["Cooking"]["parentId"] is None  # moved up a level
    owner.delete(f"/api/projects/{kitchen['id']}")
    t = owner.get(f"/api/tasks/{t['id']}").json()
    assert (t["projectId"], t["project"]) == (None, "")  # no project
    assert [x["id"] for x in owner.get("/api/tasks", params={"projectId": 0}).json()] == [t["id"]]


def test_project_depth_is_limited(owner):
    parent = None
    for i in range(4):
        parent = owner.post("/api/projects", json={"name": f"L{i}", "parentId": parent}).json()["id"]
    r = owner.post("/api/projects", json={"name": "L4", "parentId": parent})
    assert r.status_code == 400 and "4 levels" in r.json()["detail"]


def test_sections(owner):
    p = owner.post("/api/projects", json={"name": "Home"}).json()
    a = owner.post("/api/sections", json={"projectId": p["id"], "name": "Kitchen"}).json()
    b = owner.post("/api/sections", json={"projectId": p["id"], "name": "Garden"}).json()
    assert owner.post("/api/sections", json={"projectId": p["id"], "name": "kitchen"}).status_code == 409
    owner.patch(f"/api/sections/{b['id']}", json={"position": 0})
    assert [s["name"] for s in owner.get("/api/sections", params={"projectId": p["id"]}).json()] == ["Garden", "Kitchen"]
    t = add(owner, sectionId=a["id"])
    assert (t["projectId"], t["sectionId"], t["project"]) == (p["id"], a["id"], "Home")  # the section's project
    t2 = add(owner, project="Home", section="Shed")  # by name, made on the way
    assert t2["sectionId"] not in (a["id"], b["id"])
    other = owner.post("/api/projects", json={"name": "Work"}).json()
    r = owner.post("/api/tasks", json={"title": "x", "points": 1, "projectId": other["id"], "sectionId": a["id"]})
    assert r.status_code == 400 and "isn't in that project" in r.json()["detail"]
    owner.delete(f"/api/sections/{a['id']}")
    t = owner.get(f"/api/tasks/{t['id']}").json()
    assert (t["projectId"], t["sectionId"]) == (p["id"], None)  # stays in the project
    # moving to another project leaves the section behind
    t2 = owner.patch(f"/api/tasks/{t2['id']}", json={"projectId": other["id"]}).json()
    assert (t2["projectId"], t2["sectionId"]) == (other["id"], None)


# --- labels -----------------------------------------------------------------------------------------------

def test_labels_rename_and_delete_follow_the_tasks(owner):
    t = add(owner, labels=["home", "quick"])
    ls = {x["name"]: x for x in owner.get("/api/labels").json()}
    owner.patch(f"/api/labels/{ls['home']['id']}", json={"name": "house", "favorite": True})
    assert owner.get(f"/api/tasks/{t['id']}").json()["tags"] == ["house", "quick"]
    assert [x["title"] for x in owner.get("/api/tasks", params={"tag": "house"}).json()] == ["T"]
    assert owner.get("/api/tasks", params={"tag": "home"}).json() == []
    assert owner.post("/api/labels", json={"name": "Quick"}).status_code == 409
    assert owner.post("/api/labels", json={"name": "two words"}).status_code == 400
    assert owner.delete(f"/api/labels/{ls['quick']['id']}").json()["tasks"] == 1
    assert owner.get(f"/api/tasks/{t['id']}").json()["labels"] == ["house"]
    assert owner.patch(f"/api/tasks/{t['id']}", json={"labels": []}).json()["tags"] == []


# --- wallets stay separate ---------------------------------------------------------------------------------

def test_members_cannot_see_or_use_each_others_projects_and_labels(app, owner):
    bob = member(app, owner, "bob")
    mine = owner.post("/api/projects", json={"name": "Secret"}).json()
    sec = owner.post("/api/sections", json={"projectId": mine["id"], "name": "S"}).json()
    lab = owner.post("/api/labels", json={"name": "private"}).json()
    my_task = add(owner, title="Mine")
    assert bob.get("/api/projects").json() == [] and bob.get("/api/labels").json() == []
    assert bob.get("/api/sections").json() == []
    assert bob.get("/api/structure").json() == {"projects": [], "sections": [], "labels": [], "filters": []}
    assert bob.get("/api/projects", params={"member": uid(owner)}).status_code == 403
    for method, path, body in (("PATCH", f"/api/projects/{mine['id']}", {"name": "x"}),
                               ("DELETE", f"/api/projects/{mine['id']}", None),
                               ("PATCH", f"/api/sections/{sec['id']}", {"name": "x"}),
                               ("DELETE", f"/api/sections/{sec['id']}", None),
                               ("POST", "/api/sections", {"projectId": mine["id"], "name": "x"}),
                               ("PATCH", f"/api/labels/{lab['id']}", {"name": "x"}),
                               ("DELETE", f"/api/labels/{lab['id']}", None)):
        assert bob.request(method, path, json=body).status_code == 404, path
    t = add(bob, title="Bob's")
    for field in ({"projectId": mine["id"]}, {"sectionId": sec["id"]}, {"parentId": my_task["id"]}):
        r = bob.post(f"/api/tasks/{t['id']}/move", json=field)
        assert r.status_code == 404, field
        assert bob.patch(f"/api/tasks/{t['id']}", json=field).status_code == 404
        assert bob.post("/api/tasks", json={"title": "x", "points": 1, **field}).status_code == 404
    assert bob.post(f"/api/tasks/{my_task['id']}/move", json={"index": 0}).status_code == 404
    # the same names make bob his own project and label
    t = add(bob, project="Secret", tags=["private"])
    assert t["projectId"] != mine["id"]
    assert owner.get("/api/tasks", params={"tag": "private"}).json() == []
    assert [x["name"] for x in owner.get("/api/projects").json()] == ["Secret"]


def test_a_partner_neither_reads_nor_files_into_the_members_projects(app, owner):
    bob = member(app, owner, "bob", partner="me")
    bobs = bob.post("/api/projects", json={"name": "Bob's"}).json()
    me = owner.post("/api/projects", json={"name": "Mine"}).json()
    assert owner.get("/api/projects", params={"member": uid(bob)}).status_code == 403
    assert owner.post(f"/api/tasks?member={uid(bob)}", json={"title": "x", "points": 1, "projectId": bobs["id"]}).status_code == 403
    # nor can bob file into my project
    t = bob.post("/api/tasks", json={"title": "x", "points": 1, "projectId": bobs["id"]}).json()
    assert bob.post(f"/api/tasks/{t['id']}/move", json={"projectId": me["id"]}).status_code == 404


# --- sub-tasks ----------------------------------------------------------------------------------------------

def test_subtasks_follow_their_parent_and_go_four_levels_deep(owner):
    p = owner.post("/api/projects", json={"name": "Home"}).json()
    top = add(owner, title="L1", projectId=p["id"])
    chain = [top]
    for i in range(2, 5):
        chain.append(add(owner, title=f"L{i}", parentId=chain[-1]["id"]))
    assert all(t["projectId"] == p["id"] for t in chain)  # a sub-task sits where its parent does
    r = owner.post("/api/tasks", json={"title": "L5", "points": 1, "parentId": chain[-1]["id"]})
    assert r.status_code == 400 and "4 levels" in r.json()["detail"]
    # a subtree can't go under a task where it would end up too deep, nor under itself
    loose = add(owner, title="Loose")
    add(owner, title="Loose child", parentId=loose["id"])
    assert owner.patch(f"/api/tasks/{loose['id']}", json={"parentId": chain[2]["id"]}).status_code == 400
    assert owner.patch(f"/api/tasks/{top['id']}", json={"parentId": chain[3]["id"]}).status_code == 400
    assert owner.patch(f"/api/tasks/{loose['id']}", json={"parentId": chain[1]["id"]}).status_code == 200
    # moving the parent takes the whole subtree along
    work = owner.post("/api/projects", json={"name": "Work"}).json()
    owner.post(f"/api/tasks/{top['id']}/move", json={"projectId": work["id"]})
    ts = owner.get("/api/tasks", params={"projectId": work["id"]}).json()
    assert len(ts) == 6 and {t["project"] for t in ts} == {"Work"}
    # giving a sub-task its own project takes it out from under its parent
    t = owner.patch(f"/api/tasks/{chain[3]['id']}", json={"project": "Home"}).json()
    assert (t["parentId"], t["projectId"]) == (None, p["id"])


def test_each_task_pays_its_own_points(owner):
    parent = add(owner, title="Parent", points=10)
    kid = add(owner, title="Kid", points=3, parentId=parent["id"])
    grandkid = add(owner, title="Grandkid", points=1, parentId=kid["id"])
    r = owner.post(f"/api/tasks/{parent['id']}/done").json()
    assert r["wallet"]["balance"] == 10
    assert owner.get(f"/api/tasks/{kid['id']}").json()["status"] == "open"  # left open: it has its own points
    owner.post(f"/api/tasks/{kid['id']}/done")
    assert owner.get("/api/wallet").json()["balance"] == 13
    # deleting a task moves its sub-tasks up a level
    owner.post(f"/api/tasks/{kid['id']}/undo")
    assert owner.delete(f"/api/tasks/{kid['id']}").json()["deleted"]
    assert owner.get(f"/api/tasks/{grandkid['id']}").json()["parentId"] == parent["id"]


def test_a_repeating_parent_hands_its_open_subtasks_to_the_next_round(owner):
    parent = add(owner, title="Weekly clean", due="2030-01-07T10:00:00+00:00", repeat="weekly:MO",
                 labels=["home"], priority=2, scheduledAt="2030-01-07T08:00:00+00:00", durationMin=45)
    kid = add(owner, title="Hoover", parentId=parent["id"])
    owner.post(f"/api/tasks/{parent['id']}/done")
    nxt = next(t for t in owner.get("/api/tasks", params={"status": "open"}).json() if t["title"] == "Weekly clean")
    assert (nxt["labels"], nxt["priority"], nxt["durationMin"]) == (["home"], 2, 45)
    assert nxt["scheduledAt"] == "2030-01-14T08:00:00+00:00"  # kept two hours before the due time
    assert owner.get(f"/api/tasks/{kid['id']}").json()["parentId"] == nxt["id"]


# --- priority, scheduled time, duration, order ----------------------------------------------------------------

def test_priority_scheduled_and_duration(owner):
    t = add(owner, priority=1, scheduledAt="2030-01-01T09:00:00+01:00", durationMin=30)
    assert (t["priority"], t["scheduledAt"], t["durationMin"], t["due"]) == (1, "2030-01-01T08:00:00+00:00", 30, None)
    assert add(owner)["priority"] == 4
    for bad in ({"priority": 0}, {"priority": 5}, {"priority": True}, {"durationMin": -1}, {"scheduledAt": "soon"}):
        assert owner.post("/api/tasks", json={"title": "x", "points": 1, **bad}).status_code == 400, bad
    t = owner.patch(f"/api/tasks/{t['id']}", json={"priority": None, "scheduledAt": None, "durationMin": None}).json()
    assert (t["priority"], t["scheduledAt"], t["durationMin"]) == (4, None, None)
    add(owner, title="urgent", priority=1)
    assert owner.get("/api/tasks", params={"sort": "priority"}).json()[0]["title"] == "urgent"
    assert [x["title"] for x in owner.get("/api/tasks", params={"priority": 1}).json()] == ["urgent"]


def test_reorder_within_a_project(owner):
    p = owner.post("/api/projects", json={"name": "Home"}).json()
    a, b, c = (add(owner, title=x, projectId=p["id"]) for x in "abc")
    order = lambda: [t["title"] for t in owner.get("/api/tasks", params={"projectId": p["id"], "sort": "position"}).json()]
    assert order() == ["a", "b", "c"]
    owner.post(f"/api/tasks/{c['id']}/move", json={"index": 0})
    assert order() == ["c", "a", "b"]
    owner.post(f"/api/tasks/{c['id']}/move", json={"index": 99})
    assert order() == ["a", "b", "c"]
    d = add(owner, title="d", projectId=p["id"])  # new tasks go last
    assert order()[-1] == "d" and d["position"] > c["position"]
    assert owner.post(f"/api/tasks/{a['id']}/move", json={"index": "first"}).status_code == 400


def test_the_calendar_prefers_the_scheduled_time(store, owner):
    add(owner, title="Plan", due="2030-01-01T18:00:00+00:00", scheduledAt="2030-01-01T09:00:00+00:00", durationMin=90)
    feed = calendar_feed.create(store, {"id": uid(owner), "role": "admin", "name": "me"}, "title")
    row = store.one("SELECT * FROM cal_feeds WHERE id = ?", feed["id"])
    ics = calendar_feed.render(store, row, datetime(2029, 1, 1, tzinfo=UTC))
    assert "DTSTART:20300101T090000Z" in ics and "DURATION:PT90M" in ics


# --- quick add ----------------------------------------------------------------------------------------------

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def test_quick_add_reads_priority_and_section():
    r = quick.parse_line("Fix the tap p1 @home /kitchen #diy 20p", NOW)
    assert (r["title"], r["priority"], r["project"], r["section"], r["tags"], r["points"]) == \
        ("Fix the tap", 1, "home", "kitchen", ["diy"], 20)
    assert quick.task_fields(r)["priority"] == 1 and quick.task_fields(r)["section"] == "kitchen"
    r = quick.parse_line("read p5 40p", NOW)  # p5 isn't a priority, 40p is still points
    assert (r["title"], r["priority"], r["points"]) == ("read p5", None, 40)
    assert quick.parse_line("a 4p p4", NOW)["points"] == 4 and quick.parse_line("a 4p p4", NOW)["priority"] == 4
    assert quick.parse_line("pay 12/24", NOW)["section"] is None  # a date, not a section


def test_capture_files_into_a_section(owner):
    r = owner.post("/api/capture", json={"text": "Fix the tap p2 @Home /Kitchen #diy 20p"}).json()
    t = r["task"]
    assert (t["priority"], t["project"], t["tags"]) == (2, "home", ["diy"])
    assert owner.get("/api/sections").json()[0]["name"] == "kitchen"
    # a section with no project to put it in: the line waits in the inbox rather than being lost
    r = owner.post("/api/capture", json={"text": "Weed /garden 5p"}).json()
    assert r["task"] is None and r["status"] == "open"


# --- CLI ----------------------------------------------------------------------------------------------------

def test_cli_projects_sections_labels_and_move(run):  # noqa: F811
    assert run("setup", "me")[0] == 0
    code, p = run("projects", "add", "Home", "--color", "green", "--favorite")
    assert code == 0 and p["name"] == "Home" and p["favorite"]
    code, sub = run("projects", "add", "Kitchen", "--parent", "Home")
    assert sub["parentId"] == p["id"]
    assert [x["name"] for x in run("projects", "ls")[1]] == ["Home", "Kitchen"]
    code, s = run("sections", "add", "Home", "Garden")
    assert s["projectId"] == p["id"]
    assert run("sections", "ls", "--project", "Home")[1][0]["name"] == "Garden"
    code, t = run("add", "Weed", "-p", "5", "--project", "Home", "--section", "Garden", "--label", "outside",
                  "--priority", "1", "--scheduled", "2030-01-01T09:00", "--duration", "30")
    assert code == 0 and (t["sectionId"], t["labels"], t["priority"], t["durationMin"]) == (s["id"], ["outside"], 1, 30)
    code, kid = run("add", "Pull roots", "-p", "1", "--parent", str(t["id"]))
    assert kid["parentId"] == t["id"] and kid["projectId"] == p["id"]
    code, moved = run("move", str(t["id"]), "--project", "Kitchen")
    assert moved["projectId"] == sub["id"] and run("show", str(kid["id"]))[1]["projectId"] == sub["id"]
    code, top = run("move", str(kid["id"]), "--top", "--index", "0")
    assert top["parentId"] is None
    assert [x["title"] for x in run("ls", "--project", "Kitchen", "--sort", "position")[1]] == ["Pull roots", "Weed"]
    code, e = run("edit", str(t["id"]), "--priority", "4", "--label", "")
    assert (e["priority"], e["labels"]) == (4, [])
    assert run("labels", "ls")[1][0]["name"] == "outside"
    code, lab = run("labels", "edit", "outside", "--name", "garden")
    assert lab["name"] == "garden"
    assert run("labels", "rm", "garden")[1]["ok"]
    assert run("move", str(t["id"]), "--inbox")[1]["projectId"] is None
    assert [x["id"] for x in run("ls", "--inbox")[1]] == [t["id"]]
    code, r = run("projects", "rm", "Kitchen")
    assert code == 0 and r["tasks"] == 1
    code, err = run("projects", "rm", "Nope")
    assert code == 1 and "No project" in err["error"]
    code, err = run("sections", "rm", "999")
    assert code == 2


def test_new_task_columns_are_indexed(store):
    names = {r["name"] for r in store.all("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"tasks_project_status", "tasks_parent", "tasks_user_project", "task_labels_label"} <= names
    plan = " ".join(r["detail"] for r in store.all(
        "EXPLAIN QUERY PLAN SELECT * FROM tasks WHERE parent_id = 1"))
    assert "tasks_parent" in plan


def test_migration_fails_cleanly_on_a_broken_reference(tmp_path):
    """A sanity check that the step runs under the foreign-key check like the others."""
    s = Store(tmp_path / "b.db")
    with pytest.raises(sqlite3.IntegrityError):
        s.run("INSERT INTO task_labels (task_id, label_id) VALUES (999, 999)")
