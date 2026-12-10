"""Export, import, templates and backups."""

import csv
import io
import json
import sqlite3
from datetime import timedelta
from pathlib import Path

from bounty import backup, scheduler
from bounty.db import now, parse_time

FIXTURE = Path(__file__).parent / "fixtures" / "Home.csv"


def ledger_rows(store):
    return [tuple(r) for r in store.all("SELECT * FROM entries ORDER BY id")]


def table_counts(store):
    return {t: store.one(f"SELECT COUNT(*) AS n FROM {t}")["n"]
            for t in ("tasks", "inbox", "entries", "import_keys", "templates", "offers")}


def import_(client, body, **params):
    params = {k: str(v).lower() if isinstance(v, bool) else v for k, v in params.items()}
    return client.post("/api/import", params=params, content=body)


# --- export -----------------------------------------------------------------------------------------

def test_export_json_has_everything_but_secrets(owner, store):
    t = owner.post("/api/tasks", json={"title": "Gym", "points": 10, "due": "2030-01-01T10:00:00Z", "repeat": "daily"}).json()
    owner.post(f"/api/tasks/{t['id']}/done")
    owner.post("/api/tasks", json={"title": "Read", "points": 5})
    owner.post("/api/capture", json={"text": "call the dentist"})
    owner.post("/api/invites", json={"label": "Sam"})
    owner.patch("/api/settings", json={"ntfyToken": "tk_secret", "ntfyServer": "https://ntfy.sh", "timezone": "UTC"})
    store.set_setting("vapidPrivatePem", "-----BEGIN PRIVATE KEY-----")
    r = owner.get("/api/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    doc = r.json()
    assert doc["format"] == "bounty-export"
    assert {x["title"] for x in doc["tasks"]} == {"Gym", "Read"} and len(doc["tasks"]) == 3  # + the next Gym
    assert {x["status"] for x in doc["tasks"]} == {"approved", "open"}
    assert [e["kind"] for e in doc["entries"]] == ["earn"]
    assert [i["text"] for i in doc["inbox"]] == ["call the dentist"]
    assert doc["streaks"][0]["title"] == "Gym" and doc["settings"]["ntfyServer"] == "https://ntfy.sh"
    text = r.text
    assert "tk_secret" not in text and "PRIVATE KEY" not in text and "ntfyToken" not in text
    assert "token_hash" not in text and "pw_hash" not in text


def test_export_csv_one_row_per_task_and_no_formulas(owner):
    owner.post("/api/tasks", json={"title": "=HYPERLINK(\"http://x\")", "points": 5, "tags": ["a", "b"]})
    owner.post("/api/tasks", json={"title": "Plain, with a comma", "points": 2.5, "project": "Home"})
    r = owner.get("/api/export", params={"format": "csv"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 2
    by = {x["points"]: x for x in rows}
    assert by["5"]["title"].startswith("'=") and by["5"]["tags"] == "a b"
    assert by["2.5"]["title"] == "Plain, with a comma" and by["2.5"]["project"] == "Home"
    assert owner.get("/api/export", params={"format": "xml"}).status_code == 400


def test_export_round_trip_into_a_new_bounty(owner, tmp_path):
    from fastapi.testclient import TestClient

    from bounty.app import create_app

    owner.post("/api/tasks", json={"title": "Gym", "points": 10, "penalty": 4, "due": "2030-01-01T10:00:00Z",
                                   "repeat": "weekly:MO", "project": "Health", "tags": ["fit"], "notes": "legs"})
    done = owner.post("/api/tasks", json={"title": "Done one", "points": 3}).json()
    owner.post(f"/api/tasks/{done['id']}/done")
    owner.post("/api/capture", json={"text": "idea for later"})
    exported = owner.get("/api/export").content

    other = TestClient(create_app(tmp_path / "other" / "bounty.db", run_scheduler=False))
    other.post("/api/setup", json={"name": "me", "password": "owner-pass"})
    r = import_(other, exported).json()
    assert (r["format"], r["created"], r["inboxed"], r["skipped"]) == ("bounty", 1, 1, 1)
    t = other.get("/api/tasks").json()[0]
    assert (t["title"], t["points"], t["penalty"], t["repeat"], t["project"], t["tags"], t["notes"]) == \
        ("Gym", 10, 4, "weekly:MO", "Health", ["fit"], "legs")
    assert t["due"] == "2030-01-01T10:00:00+00:00"
    assert [i["text"] for i in other.get("/api/capture").json()] == ["idea for later"]
    assert other.get("/api/ledger").json() == []  # never the ledger
    again = import_(other, exported).json()
    assert (again["created"], again["inboxed"]) == (0, 0)
    # into the Bounty it came from: nothing is duplicated either
    same = import_(owner, exported).json()
    assert (same["created"], same["inboxed"]) == (0, 0)


def test_export_holds_only_your_own_data(owner, partner, client):
    owner.post("/api/tasks", json={"title": "Mine", "points": 3})
    partner.post("/api/tasks", json={"title": "Theirs", "points": 2})
    doc = partner.get("/api/export").json()
    assert [t["title"] for t in doc["tasks"]] == ["Theirs"]
    assert client.get("/api/export").status_code == 401


# --- import -----------------------------------------------------------------------------------------

def test_todoist_import(owner, store):
    r = import_(owner, FIXTURE.read_bytes(), filename="Home.csv")
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["format"] == "todoist" and not r["dryRun"]
    # only the task that says "40p" has points; everything else waits in the inbox
    assert (r["created"], r["inboxed"], r["skipped"]) == (1, 9, 0)
    assert any("third tuesday" in w for w in r["warnings"]) and any("EXTRA_THING" in w for w in r["warnings"])
    t = owner.get("/api/tasks").json()[0]
    assert (t["title"], t["points"], t["penalty"], t["project"]) == ("Clean the garage", 40, 0, "Home")
    assert t["notes"] == "Borrow the van from Sam"  # the note row
    lines = [i["text"] for i in owner.get("/api/capture").json()]
    assert "Take out the trash #chores @Home" in lines[0] and lines[0].endswith("weekly:MO")
    assert lines.count(next(x for x in lines if x.startswith("Buy milk"))) == 2  # the row appears twice in the file
    # an inbox line files back into the same task
    trash = owner.get("/api/capture").json()[0]
    filed = owner.post(f"/api/capture/{trash['id']}/file", json={"points": 5}).json()["task"]
    assert (filed["title"], filed["repeat"], filed["project"], filed["tags"]) == \
        ("Take out the trash", "weekly:MO", "Home", ["chores"])  # @home finds the project Home
    assert ledger_rows(store) == []


def test_todoist_import_with_default_points(owner, store):
    r = import_(owner, FIXTURE.read_bytes(), filename="Home.csv", defaultPoints=5).json()
    assert (r["created"], r["inboxed"], r["skipped"]) == (10, 0, 0)
    ts = {t["title"]: t for t in owner.get("/api/tasks", params={"limit": 100}).json()}
    assert ts["Clean the garage"]["points"] == 40 and ts["Sort the tools"]["points"] == 5
    # a sub-task of a task, in a section, with Todoist's priority and duration
    assert ts["Sort the tools"]["parentId"] == ts["Clean the garage"]["id"] and ts["Sort the tools"]["notes"] == ""
    assert ts["Clean the garage"]["priority"] == 1 and ts["Renew passport"]["priority"] == 2
    assert ts["Water the plants"]["durationMin"] == 15
    assert ts["Water the plants"]["repeat"] == "daily" and parse_time(ts["Water the plants"]["due"]).hour == 8
    assert ts["Water the plants"]["notes"] == "Kitchen ones need less, the fern more"
    assert ts["Renew passport"]["due"] == "2030-01-15T23:59:00+00:00"
    assert ts["Fix the bike"]["due"] == "2030-03-01T23:59:00+00:00"  # from DEADLINE
    assert ts["Buy milk"]["tags"] == ["shopping"]  # the label; the section is a section now
    sections = {s["id"]: s["name"] for s in owner.get("/api/sections").json()}
    assert sections[ts["Buy milk"]["sectionId"]] == "Errands" and ts["Fix the bike"]["sectionId"] == ts["Buy milk"]["sectionId"]
    assert ts["Water the plants"]["sectionId"] is None
    assert "Todoist date: the third tuesday" in ts["Call the plumber, again"]["notes"]
    assert all(t["penalty"] == 0 for t in ts.values())
    # already overdue when it arrived: never charged
    assert ts["Return library books"]["overdue"] and ts["Return library books"]["penalized"]
    scheduler.tick(store)
    assert ledger_rows(store) == []


def test_reimport_is_idempotent(owner, store):
    first = import_(owner, FIXTURE.read_bytes(), filename="Home.csv", defaultPoints=5).json()
    before = table_counts(store)
    again = import_(owner, FIXTURE.read_bytes(), filename="Home.csv", defaultPoints=5).json()
    assert (again["created"], again["inboxed"], again["skipped"]) == (0, 0, first["created"])
    assert {i["reason"] for i in again["items"]} == {"imported before"}
    assert table_counts(store) == before
    # without points the rows were inboxed the first time; still nothing twice
    assert import_(owner, FIXTURE.read_bytes(), filename="Home.csv").json()["inboxed"] == 0


def test_dry_run_changes_nothing(owner, store):
    before = table_counts(store)
    r = import_(owner, FIXTURE.read_bytes(), filename="Home.csv", defaultPoints=5, dryRun=True).json()
    assert r["dryRun"] and r["created"] == 10
    assert table_counts(store) == before
    assert import_(owner, FIXTURE.read_bytes(), filename="Home.csv", defaultPoints=5).json()["created"] == 10


def test_import_never_touches_the_ledger(owner, store):
    t = owner.post("/api/tasks", json={"title": "x", "points": 7}).json()
    owner.post(f"/api/tasks/{t['id']}/done")
    before = ledger_rows(store)
    exported = owner.get("/api/export").content
    import_(owner, FIXTURE.read_bytes(), filename="Home.csv", defaultPoints=5, penalty=2)
    import_(owner, exported)
    doc = json.loads(exported)
    doc["entries"].append({"kind": "earn", "points": 1000})
    doc["tasks"] = []
    import_(owner, json.dumps(doc).encode())
    scheduler.tick(store)  # the imported overdue task with a penalty is not charged
    assert ledger_rows(store) == before


def test_import_refuses_what_it_cannot_read(owner, partner):
    assert import_(owner, b"").status_code == 400
    assert import_(owner, b"just some text").status_code == 400
    assert import_(owner, b'{"tasks": []}').status_code == 400  # JSON, but not ours
    assert import_(owner, b"TYPE,CONTENT\ntask,x", defaultPoints=0).status_code == 400
    assert import_(owner, b"TYPE,CONTENT\ntask,ok", format="nope").status_code == 400
    r = import_(partner, FIXTURE.read_bytes())  # a member imports into their own lists
    assert r.status_code == 200 and not owner.get("/api/capture").json()


def test_minimal_todoist_csv_and_bad_rows(owner):
    body = "﻿TYPE,CONTENT,DATE\ntask,Just a title,\ntask,@onlylabel,\nwidget,???,\ntask,Huge 999999p,\n".encode()
    r = import_(owner, body, project="Inbox").json()
    assert (r["created"], r["inboxed"], r["skipped"]) == (0, 1, 2)
    reasons = {i["title"]: i.get("reason") for i in r["items"]}
    assert reasons["@onlylabel"] == "no title" and "100000" in reasons["Huge"]
    assert any("widget" in w for w in r["warnings"])


# --- templates ---------------------------------------------------------------------------------------

def test_templates(owner, store):
    soon = (now() + timedelta(hours=2)).isoformat()
    owner.post("/api/tasks", json={"title": "Pack", "points": 5, "project": "Trip", "due": soon, "tags": ["t"]})
    owner.post("/api/tasks", json={"title": "Passport", "points": 3, "penalty": 1, "project": "Trip"})
    owner.post("/api/tasks", json={"title": "Elsewhere", "points": 1})
    t = owner.post("/api/templates", json={"name": "Trip", "project": "Trip"}).json()
    assert t["count"] == 2 and {e["title"] for e in t["tasks"]} == {"Pack", "Passport"}
    pack = next(e for e in t["tasks"] if e["title"] == "Pack")
    assert 119 <= pack["dueOffset"] <= 120 and pack["tags"] == ["t"]
    assert owner.post("/api/templates", json={"name": "trip", "project": "Trip"}).status_code == 409
    assert owner.post("/api/templates", json={"name": "Trip", "project": "Trip", "replace": True}).status_code == 200
    assert owner.post("/api/templates", json={"name": "Empty", "project": "Nope"}).status_code == 400
    assert [x["name"] for x in owner.get("/api/templates").json()] == ["Trip"]

    before = now()
    r = owner.post("/api/templates/Trip/apply", json={"project": "Trip 2", "idem_key": "k1"}).json()
    made = {x["title"]: x for x in r["tasks"]}
    assert set(made) == {"Pack", "Passport"} and all(x["project"] == "Trip 2" for x in made.values())
    assert made["Passport"]["due"] is None and made["Passport"]["penalty"] == 1
    due = parse_time(made["Pack"]["due"])
    assert before + timedelta(minutes=118) <= due <= now() + timedelta(minutes=121)
    again = owner.post(f"/api/templates/{t['id']}/apply", json={"idem_key": "k1"}).json()
    assert again["replayed"] and [x["id"] for x in again["tasks"]] == [x["id"] for x in r["tasks"]]
    assert ledger_rows(store) == []
    assert owner.delete("/api/templates/Trip").json()["ok"]
    assert owner.get("/api/templates").json() == []
    assert owner.post("/api/templates/Trip/apply", json={}).status_code == 404


def test_template_from_an_overdue_task_lands_in_the_next_day(owner):
    late = owner.post("/api/tasks", json={"title": "Late", "points": 1, "due": (now() - timedelta(hours=3)).isoformat()}).json()
    t = owner.post("/api/templates", json={"name": "L", "taskIds": [late["id"]]}).json()
    assert 0 <= t["tasks"][0]["dueOffset"] < 1440
    made = owner.post("/api/templates/L/apply", json={}).json()["tasks"][0]
    assert not made["overdue"]


def test_templates_are_per_member(owner, partner):
    t = owner.post("/api/tasks", json={"title": "Mine", "points": 3, "project": "Home"}).json()
    owner.post("/api/templates", json={"name": "Home", "project": "Home"})
    assert partner.get("/api/templates").json() == []
    assert partner.post("/api/templates", json={"name": "Steal", "taskIds": [t["id"]]}).status_code == 403


# --- backups -----------------------------------------------------------------------------------------

def test_backup_now_writes_a_readable_copy(owner, store, tmp_path):
    owner.post("/api/tasks", json={"title": "Keep me", "points": 5})
    b = owner.post("/api/backup").json()
    path = tmp_path / "backups" / b["name"]
    assert path.is_file() and b["size"] == path.stat().st_size
    c = sqlite3.connect(path)
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert c.execute("SELECT title FROM tasks").fetchall() == [("Keep me",)]
    assert not list((tmp_path / "backups").glob("*.part")) and not list((tmp_path / "backups").glob("*-wal"))
    assert [x["name"] for x in owner.get("/api/backups").json()] == [b["name"]]


def test_backups_are_daily_and_keep_14(store, tmp_path):
    start = now().replace(hour=12)
    assert scheduler.tick(store, start)["backup"] is not None
    assert scheduler.tick(store, start + timedelta(minutes=1))["backup"] is None  # once a day
    assert len(backup.list_backups(store)) == 1
    for d in range(1, 20):
        scheduler.tick(store, start + timedelta(days=d))
    names = [b["name"] for b in backup.list_backups(store)]
    assert len(names) == backup.KEEP == 14
    assert names[0] == f"bounty-{start + timedelta(days=19):%Y%m%d}.db"
    assert names[-1] == f"bounty-{start + timedelta(days=6):%Y%m%d}.db"


def test_backups_need_the_owner(partner, client):
    assert partner.post("/api/backup").status_code == 403
    assert partner.get("/api/backups").status_code == 403
    assert client.post("/api/backup").status_code == 401
