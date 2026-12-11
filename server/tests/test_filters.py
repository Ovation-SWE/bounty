"""The filter language, saved filters, full-text search, layouts and bulk actions."""

from datetime import UTC, datetime, timedelta

import pytest

from bounty import filters
from bounty.filters import FilterError, parse

from conftest import member, uid

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)  # a Thursday


def at(days=0, hours=0):
    return (NOW + timedelta(days=days, hours=hours)).isoformat()


def ids(result, group=0):
    return [t["title"] for t in result["groups"][group]["tasks"]]


def titles(store, user_id, q):
    return sorted(t["title"] for g in filters.run(store, user_id, q, at=NOW)["groups"] for t in g["tasks"])


# --- parsing ------------------------------------------------------------------------------------------

def test_parse_shapes():
    [(text, tree)] = parse("today | overdue & !p1")
    assert text == "today | overdue & !p1"
    assert tree[0] == "or" and tree[2][0] == "and" and tree[2][2][0] == "not"
    groups = parse("today, @Work & (p1 | p2) , #errand")
    assert [g for g, _ in groups] == ["today", "@Work & (p1 | p2)", "#errand"]
    [(_, tree)] = parse('@"R&D (lab)" & #a')
    assert tree[1][1].text == "@R&D (lab)"
    [(_, tree)] = parse('"two words"')
    assert tree[1].phrase and tree[1].text == "two words"


@pytest.mark.parametrize("query,pos,words", [
    ("today &", 7, "missing"),
    ("(today | p1", 0, "isn't closed"),
    ("today p1", 0, "Unknown filter"),
    ("today, ", 6, "empty"),
    (", today", 0, "empty"),
    ("p1 )", 3, "Unexpected"),
    ("& p1", 0, "Expected a filter"),
    ('"open', 0, "quote"),
    ("due before: someday", 11, "Not a date"),
    ("status: maybe", 0, "status is one of"),
])
def test_parse_errors_say_where(query, pos, words):
    got = filters.check(query)
    assert not got["ok"] and got["pos"] == pos and words in got["error"], got


def test_unknown_word_suggests_search():
    assert "search: groceries" in filters.check("groceries")["error"]
    assert filters.check("")["ok"] is False


# --- running ------------------------------------------------------------------------------------------

@pytest.fixture
def data(owner, store):
    me = uid(owner)
    owner.post("/api/projects", json={"name": "Work"})
    sub = owner.post("/api/projects", json={"name": "Clients", "parentId": owner.get("/api/projects").json()[0]["id"]}).json()
    owner.post("/api/projects", json={"name": "Home"})
    owner.post("/api/sections", json={"projectId": owner.get("/api/projects").json()[0]["id"], "name": "Next"})

    def add(title, **kw):
        r = owner.post("/api/tasks", json={"title": title, "points": kw.pop("points", 5), **kw})
        assert r.status_code == 200, r.text
        return r.json()
    add("od", due=at(-2), project="Work", priority=1, tags=["errand"])
    add("today", due=at(0, 6), project="Clients")
    add("tomorrow", due=at(1), project="Home", tags=["errand", "phone"])
    add("next week", due=at(6), points=20)
    add("far", due=at(40), repeat="weekly:MO")
    add("undated", project="Work", section="Next", notes="call the bank about the card", priority=2)
    parent = add("parent", project="Home")
    add("child", parentId=parent["id"], scheduledAt=at(2))
    done = add("finished", points=3)
    owner.post(f"/api/tasks/{done['id']}/done")
    return {"me": me, "sub": sub}


def test_date_terms(store, data):
    me = data["me"]
    assert titles(store, me, "today") == ["today"]
    assert titles(store, me, "tomorrow | tom") == ["tomorrow"]
    assert titles(store, me, "overdue") == ["od"]
    assert titles(store, me, "od | today") == ["od", "today"]
    assert titles(store, me, "no date") == ["child", "parent", "undated"]
    assert titles(store, me, "next 7 days") == ["next week", "today", "tomorrow"]
    assert titles(store, me, "3 days") == ["today", "tomorrow"]
    assert titles(store, me, "due before: tomorrow") == ["od", "today"]
    assert titles(store, me, "due after: 2026-12-11") == ["far", "next week"]
    assert titles(store, me, "due: dec 11") == ["tomorrow"]
    assert titles(store, me, "due before: +7d & due after: today") == ["next week", "tomorrow"]
    assert titles(store, me, f"due before: {at(0)}") == ["od"]
    assert titles(store, me, "scheduled") == ["child"]
    assert titles(store, me, "scheduled: sat") == ["child"]
    assert titles(store, me, "has date & !no date & recurring") == ["far"]


def test_where_and_what_terms(store, data):
    me = data["me"]
    assert titles(store, me, "@Work") == ["od", "undated"]
    assert titles(store, me, "@work") == ["od", "undated"]  # any case
    assert titles(store, me, "@@Work") == ["od", "today", "undated"]  # with sub-projects
    assert titles(store, me, "projects: Work") == titles(store, me, "@@Work")
    assert titles(store, me, "project: Home") == ["child", "parent", "tomorrow"]
    assert titles(store, me, "@W*") == ["od", "undated"]
    assert titles(store, me, "no project") == ["far", "next week"]
    assert titles(store, me, "#errand") == ["od", "tomorrow"]
    assert titles(store, me, "label: phone") == ["tomorrow"]
    assert titles(store, me, "#errand & !#phone") == ["od"]
    assert titles(store, me, "no labels & @Home") == ["child", "parent"]
    assert titles(store, me, "/Next") == ["undated"] == titles(store, me, "section: next")
    assert titles(store, me, "p1 | p2") == ["od", "undated"]
    assert titles(store, me, "priority: 2") == ["undated"]
    assert titles(store, me, "no priority & @Home") == ["child", "parent", "tomorrow"]
    assert titles(store, me, "subtask") == ["child"]
    assert titles(store, me, "!subtask & @Home") == ["parent", "tomorrow"]
    assert titles(store, me, "has subtasks") == ["parent"]
    assert titles(store, me, "points > 10") == ["next week"]
    assert titles(store, me, "points >= 5 & points <= 5 & penalty < 3 & @Work") == ["od", "undated"]
    assert titles(store, me, "search: bank") == ["undated"] == titles(store, me, '"bank card"')
    assert titles(store, me, "#nothing") == []


def test_status_and_groups(store, data):
    me = data["me"]
    assert "finished" not in titles(store, me, "no project")  # open only by default
    assert titles(store, me, "status: approved") == ["finished"]  # no reviewer: checked off is approved
    assert titles(store, me, "status: done") == []
    assert titles(store, me, "status: finished & points < 4") == ["finished"]
    assert "finished" in titles(store, me, "all")
    r = filters.run(store, me, "overdue, today, #errand", at=NOW)
    assert [g["name"] for g in r["groups"]] == ["overdue", "today", "#errand"]
    assert ids(r, 0) == ["od"] and ids(r, 1) == ["today"] and ids(r, 2) == ["od", "tomorrow"]


def test_the_timezone_is_the_members(owner, store):
    owner.patch("/api/settings", json={"timezone": "Pacific/Auckland"})  # UTC+13 in December
    owner.post("/api/tasks", json={"title": "late", "points": 1, "due": "2026-12-10T11:30:00Z"})  # Dec 11 00:30 there
    then = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)  # Dec 10 23:00 there
    assert ids(filters.run(store, uid(owner), "tomorrow", at=then)) == ["late"]
    assert ids(filters.run(store, uid(owner), "today", at=then)) == []


def test_user_text_never_reaches_sql(store, data):
    me = data["me"]
    for evil in ["@'; DROP TABLE tasks; --", "#x' OR 1=1 --", "search: '; DROP TABLE tasks --", "/%", "@_ork"]:
        assert titles(store, me, evil) == []
    assert store.one("SELECT COUNT(*) AS n FROM tasks")["n"] > 0


def test_filter_routes_and_member_scoping(app, owner, partner, store, data):
    # The route runs at the real clock (the data is pinned to NOW), so compare it with the engine at that time.
    got = owner.get("/api/filter", params={"query": "overdue | today | tomorrow"}).json()
    assert ids(got) == ids(filters.run(store, data["me"], "overdue | today | tomorrow")) != []
    r = owner.get("/api/filter", params={"query": "today &"})
    assert r.status_code == 400 and "character 8" in r.json()["detail"]
    assert owner.get("/api/filter/check", params={"query": "p1 |"}).json()["pos"] == 4
    # pal reviews me: may run my filters with member; pal's own list is empty
    assert partner.get("/api/filter", params={"query": "all"}).json()["groups"][0]["tasks"] == []
    got = partner.get("/api/filter", params={"query": "#errand", "member": data["me"]}).json()
    assert len(got["groups"][0]["tasks"]) == 2
    other = member(app, owner, "zed")
    assert other.get("/api/filter", params={"query": "all", "member": data["me"]}).status_code == 403
    assert other.get("/api/filter", params={"query": "all"}).json()["groups"][0]["tasks"] == []


# --- saved filters ------------------------------------------------------------------------------------

def test_saved_filters(app, owner, partner):
    f = owner.post("/api/filters", json={"name": "Focus", "query": "today | overdue", "color": "red",
                                         "favorite": True}).json()
    assert f["name"] == "Focus" and f["favorite"] and f["layout"] == "list" and f["color"] == "red"
    g = owner.post("/api/filters", json={"name": "Errands", "query": "#errand"}).json()
    assert owner.post("/api/filters", json={"name": "focus", "query": "p1"}).status_code == 409
    bad = owner.post("/api/filters", json={"name": "Bad", "query": "today &&"})
    assert bad.status_code == 400 and "character" in bad.json()["detail"]
    assert owner.patch(f"/api/filters/{g['id']}", json={"layout": "sideways"}).status_code == 400
    assert owner.patch(f"/api/filters/{g['id']}", json={"layout": "board", "favorite": True}).json()["layout"] == "board"
    owner.patch(f"/api/filters/{g['id']}", json={"position": 0})
    assert [x["name"] for x in owner.get("/api/filters").json()] == ["Errands", "Focus"]
    assert owner.get("/api/structure").json()["filters"][0]["name"] == "Errands"
    run = owner.get(f"/api/filters/{f['id']}/run").json()
    assert run["filter"]["id"] == f["id"] and run["groups"][0]["name"] == "today | overdue"
    # a reviewer reads them; someone else gets a 404
    assert partner.get(f"/api/filters/{f['id']}").status_code == 200
    zed = member(app, owner, "zed")
    assert zed.get(f"/api/filters/{f['id']}").status_code == 404
    assert zed.delete(f"/api/filters/{f['id']}").status_code == 404
    assert owner.delete(f"/api/filters/{f['id']}").json()["ok"]
    assert [x["name"] for x in owner.get("/api/filters").json()] == ["Errands"]


def test_project_layout(owner):
    p = owner.post("/api/projects", json={"name": "Work"}).json()
    assert p["layout"] == "list"
    assert owner.patch(f"/api/projects/{p['id']}", json={"layout": "board"}).json()["layout"] == "board"
    assert owner.patch(f"/api/projects/{p['id']}", json={"layout": "grid"}).status_code == 400


# --- search -------------------------------------------------------------------------------------------

def test_search_titles_notes_and_comments(app, owner, partner, store):
    a = owner.post("/api/tasks", json={"title": "Renew passport", "points": 5}).json()
    b = owner.post("/api/tasks", json={"title": "Taxes", "points": 5, "notes": "the passport photo too"}).json()
    c = owner.post("/api/tasks", json={"title": "Call", "points": 5}).json()
    owner.post(f"/api/tasks/{c['id']}/comments", json={"body": "ask about the Passports office hours"})
    got = owner.get("/api/search", params={"q": "passport"}).json()
    assert [t["id"] for t in got] == [a["id"], b["id"], c["id"]]  # title beats notes beats comments
    assert "passport" in got[1]["snippet"].lower()
    assert [t["id"] for t in owner.get("/api/search", params={"q": "pass phot"}).json()] == [b["id"]]  # prefixes, all words
    # the index follows edits, comments and deletes
    owner.patch(f"/api/tasks/{a['id']}", json={"title": "Renew licence"})
    assert a["id"] not in [t["id"] for t in owner.get("/api/search", params={"q": "passport"}).json()]
    cm = owner.get(f"/api/tasks/{c['id']}/comments").json()[0]
    owner.delete(f"/api/comments/{cm['id']}")
    owner.delete(f"/api/tasks/{b['id']}")
    assert owner.get("/api/search", params={"q": "passport"}).json() == []
    # the old ?q= still finds substrings, and now comments too
    owner.post(f"/api/tasks/{c['id']}/comments", json={"body": "dentist on friday"})
    assert [t["id"] for t in owner.get("/api/tasks", params={"q": "dentist"}).json()] == [c["id"]]
    assert [t["id"] for t in owner.get("/api/tasks", params={"q": "icen"}).json()] == [a["id"]]
    # scoped: the reviewer with member, nobody else
    assert [t["id"] for t in partner.get("/api/search", params={"q": "dentist", "member": uid(owner)}).json()] == [c["id"]]
    assert partner.get("/api/search", params={"q": "dentist"}).json() == []
    assert owner.get("/api/search", params={"q": "!!!"}).json() == []


def test_search_without_fts(owner, store):
    for r in store.all("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'task_fts%'"):
        store.run(f"DROP TRIGGER {r['name']}")
    store.run("DROP TABLE task_fts")
    owner.post("/api/tasks", json={"title": "Renew passport", "points": 5})
    assert [t["title"] for t in owner.get("/api/search", params={"q": "passport"}).json()] == ["Renew passport"]
    assert owner.get("/api/filter", params={"query": "search: pass"}).json()["groups"][0]["tasks"][0]["title"] == "Renew passport"


# --- bulk ---------------------------------------------------------------------------------------------

def test_bulk_actions(owner, store):
    owner.patch("/api/settings", json={"timezone": "Europe/Berlin"})
    a = owner.post("/api/tasks", json={"title": "A", "points": 5, "due": "2026-12-20T08:30:00Z"}).json()
    b = owner.post("/api/tasks", json={"title": "B", "points": 7}).json()
    r = owner.post("/api/tasks/bulk", json={"action": "reschedule", "ids": [a["id"], b["id"]], "date": "2026-12-24"}).json()
    assert r["ok"] == 2 and r["failed"] == 0
    assert r["results"][0]["task"]["due"] == "2026-12-24T08:30:00+00:00"  # same clock time (09:30 Berlin)
    assert r["results"][1]["task"]["due"] == "2026-12-24T17:00:00+00:00"  # 6pm Berlin
    r = owner.post("/api/tasks/bulk", json={"action": "priority", "ids": [a["id"], 999], "priority": 1}).json()
    assert r["ok"] == 1 and r["results"][1] == {"id": 999, "ok": False, "error": "No task #999.", "status": 404}
    owner.post("/api/tasks/bulk", json={"action": "label", "ids": [a["id"], b["id"]], "label": "#urgent"})
    assert owner.get(f"/api/tasks/{b['id']}").json()["labels"] == ["urgent"]
    owner.post("/api/tasks/bulk", json={"action": "unlabel", "ids": [b["id"]], "label": "urgent"})
    assert owner.get(f"/api/tasks/{b['id']}").json()["labels"] == []
    p = owner.post("/api/projects", json={"name": "Work"}).json()
    r = owner.post("/api/tasks/bulk", json={"action": "move", "ids": [a["id"], b["id"]], "projectId": p["id"]}).json()
    assert {x["task"]["project"] for x in r["results"]} == {"Work"}
    r = owner.post("/api/tasks/bulk", json={"action": "move", "ids": [b["id"]], "index": 0}).json()
    assert r["results"][0]["task"]["position"] == 1
    r = owner.post("/api/tasks/bulk", json={"action": "complete", "ids": [a["id"], b["id"]], "idem_key": "k1"}).json()
    assert r["ok"] == 2 and owner.get("/api/wallet").json()["balance"] == 12
    again = owner.post("/api/tasks/bulk", json={"action": "complete", "ids": [a["id"], b["id"]], "idem_key": "k1"}).json()
    assert again["replayed"] and again["ok"] == 2 and owner.get("/api/wallet").json()["balance"] == 12
    assert owner.post("/api/tasks/bulk", json={"action": "fly", "ids": [1]}).status_code == 400
    assert owner.post("/api/tasks/bulk", json={"action": "delete", "ids": []}).status_code == 400
    c = owner.post("/api/tasks", json={"title": "C", "points": 1}).json()
    r = owner.post("/api/tasks/bulk", json={"action": "delete", "ids": [c["id"]]}).json()
    assert r["results"][0]["deleted"] is True


def test_bulk_respects_reviewers_and_wallets(app, owner, partner, store):
    t = owner.post("/api/tasks", json={"title": "Gym", "points": 10, "penalty": 5, "due": at(1)}).json()
    store.run("UPDATE tasks SET created = ? WHERE id = ?", at(-1), t["id"])  # past the grace period
    r = owner.post("/api/tasks/bulk", json={"action": "reschedule", "ids": [t["id"]], "date": "2027-01-05"}).json()
    assert r["changes"] == 1 and r["results"][0]["change"]["status"] == "pending"
    assert owner.get(f"/api/tasks/{t['id']}").json()["due"] == t["due"]  # waits for the reviewer
    r = owner.post("/api/tasks/bulk", json={"action": "delete", "ids": [t["id"]]}).json()
    assert r["results"][0]["deleted"] is False and r["results"][0]["change"]["kind"] == "delete"
    # the reviewer can't check it off for them; a stranger can't see it at all
    r = partner.post("/api/tasks/bulk", json={"action": "complete", "ids": [t["id"]]}).json()
    assert r["results"][0]["status"] == 403
    zed = member(app, owner, "zed")
    assert zed.post("/api/tasks/bulk", json={"action": "priority", "ids": [t["id"]], "priority": 1}).json()["results"][0]["status"] == 404


def test_ai_query_from_params():
    assert filters.from_params({"status": "open", "project": "R&D", "tag": "x", "q": "bank card!"}) == \
        'status: open & @"R&D" & #x & search: bank card'
    assert filters.check(filters.from_params({"dueBefore": "2026-12-09T15:30:00+00:00"}))["ok"]
    assert filters.from_params({}) is None
    with pytest.raises(FilterError):
        parse("p1 &")


def test_filter_assist_adds_a_query():
    from bounty import ai
    base = {"status": "open", "project": "Work", "tag": None, "q": None, "dueBefore": None, "dueAfter": None,
            "explanation": "Work"}
    assert ai.read_filter({**base, "query": "@Work & overdue"})["query"] == "@Work & overdue"
    got = ai.read_filter({**base, "query": "@Work &&"})  # not a valid query: made from the params instead
    assert got["query"] == "status: open & @Work" and got["params"] == {"status": "open", "project": "Work"}
    assert ai.read_filter(base)["query"] == "status: open & @Work"  # older answers have no query
