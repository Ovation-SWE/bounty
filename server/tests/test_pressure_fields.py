"""P0 of pressure and recovery: effort, dread, cue and first step on tasks, everywhere a task's fields go."""

from conftest import member


def test_fields_round_trip_through_create_edit_and_export(owner):
    t = owner.post("/api/tasks", json={"title": "Thesis", "points": 10, "effort": 45, "dread": 4, "cue": "after lunch",
                                       "firstStep": "open the doc"}).json()
    assert (t["effort"], t["dread"], t["cue"], t["firstStep"]) == (45, 4, "after lunch", "open the doc")
    t = owner.patch(f"/api/tasks/{t['id']}", json={"effort": None, "dread": 2}).json()
    assert t["effort"] is None and t["dread"] == 2 and t["change"] is None
    assert owner.patch(f"/api/tasks/{t['id']}", json={"dread": 6}).status_code == 400
    assert owner.patch(f"/api/tasks/{t['id']}", json={"effort": -1}).status_code == 400
    doc = owner.get("/api/export").json()
    exported = next(x for x in doc["tasks"] if x["id"] == t["id"])
    assert (exported["dread"], exported["cue"], exported["firstStep"]) == (2, "after lunch", "open the doc")


def test_import_keeps_the_fields(app, owner):
    owner.post("/api/tasks", json={"title": "Thesis", "points": 10, "effort": 45, "dread": 4, "cue": "after lunch",
                                   "firstStep": "open the doc"})
    doc = owner.get("/api/export").json()
    other = member(app, owner, "ann")
    r = other.post("/api/import?format=bounty", content=__import__("json").dumps(doc))
    assert r.status_code == 200, r.text
    got = other.get("/api/tasks").json()[0]
    assert (got["effort"], got["dread"], got["cue"], got["firstStep"]) == (45, 4, "after lunch", "open the doc")


def test_they_are_not_penalty_easing(app, owner, partner):
    """With a reviewer, the new fields apply at once (they never ease a penalty)."""
    t = owner.post("/api/tasks", json={"title": "x", "points": 10, "due": "2099-01-01T10:00:00Z"}).json()
    app.state.store.run("UPDATE tasks SET created = '2000-01-01T00:00:00+00:00' WHERE id = ?", t["id"])
    r = owner.patch(f"/api/tasks/{t['id']}", json={"effort": 30, "dread": 5, "cue": "c", "firstStep": "f"}).json()
    assert r["change"] is None and r["effort"] == 30
    kinds = [a["data"].get("fields") for a in owner.get(f"/api/tasks/{t['id']}/activity").json() if a["kind"] == "updated"]
    assert kinds and set(kinds[0]) == {"effort", "dread", "cue", "firstStep"}


def test_quick_capture_reads_them(owner):
    r = owner.post("/api/capture", json={"text": "write report ~1h d3 10p > open the doc"}).json()
    t = r["task"]
    assert (t["title"], t["effort"], t["dread"], t["firstStep"]) == ("write report", 60, 3, "open the doc")


def test_filters(owner):
    owner.post("/api/tasks", json={"title": "big", "points": 1, "effort": 90, "dread": 5, "cue": "c"})
    owner.post("/api/tasks", json={"title": "small", "points": 1, "effort": 10})
    run = lambda q: [t["title"] for g in owner.get("/api/filter", params={"query": q}).json()["groups"] for t in g["tasks"]]
    assert run("effort > 30") == ["big"]
    assert run("dread >= 4") == ["big"]
    assert run("has: cue") == ["big"]
    assert sorted(run("no cue")) == ["small"]
    assert sorted(run("no first step")) == ["big", "small"]


def test_repeats_copy_them(app, owner):
    from bounty import scheduler
    from bounty.db import parse_time
    t = owner.post("/api/tasks", json={"title": "gym", "points": 1, "due": "2026-01-01T10:00:00Z", "repeat": "daily",
                                       "effort": 40, "cue": "after work", "firstStep": "pack bag"}).json()
    scheduler.tick(app.state.store, parse_time("2026-01-03T10:00:00Z"))
    nxt = [x for x in owner.get("/api/tasks").json() if x["id"] != t["id"] and x["title"] == "gym"][0]
    assert (nxt["effort"], nxt["cue"], nxt["firstStep"]) == (40, "after work", "pack bag")
