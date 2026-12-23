"""GET /api/sync, the change log behind it, early ETags, Store.keep and the event stream."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from bounty import web
from bounty.app import STATIC
from bounty.db import BOOT


def sync(who, r=None):
    return who.get("/api/sync", params={"since": r["token"], "structure": r["structureTag"]} if r else {}).json()


def add(who, title="x", **kw):
    return who.post("/api/tasks", json={"title": title, "points": 1, **kw}).json()


def test_first_everything_then_only_what_changed(owner):
    a, b = add(owner, "a"), add(owner, "b", project="Home")
    r = sync(owner)
    assert r["reset"] and {t["id"] for t in r["tasks"]} == {a["id"], b["id"]} and not r["gone"]
    assert r["tasks"] == owner.get("/api/tasks?status=active").json()
    assert r["structure"] == owner.get("/api/structure").json() and r["facets"] == owner.get("/api/facets").json()
    assert r["summary"]["counts"]["open"] == 2

    n = sync(owner, r)
    assert not n["reset"] and n["tasks"] == [] and n["gone"] == [] and "structure" not in n and n["token"] == r["token"]

    owner.patch(f"/api/tasks/{a['id']}", json={"title": "a2"})
    n = sync(owner, r)
    assert [t["title"] for t in n["tasks"]] == ["a2"] and "structure" not in n

    owner.post(f"/api/tasks/{b['id']}/done")
    m = sync(owner, n)
    assert m["tasks"] == [] and m["gone"] == [b["id"]]
    owner.post(f"/api/tasks/{b['id']}/undo")
    assert [t["id"] for t in sync(owner, m)["tasks"]] == [b["id"]]
    owner.delete(f"/api/tasks/{a['id']}")
    assert sync(owner, m)["gone"] == [a["id"]]
    owner.post("/api/projects", json={"name": "New"})
    assert "New" in [p["name"] for p in sync(owner, m)["structure"]["projects"]]


def test_replaying_deltas_always_ends_where_a_full_sync_does(owner, partner):
    """Whatever happens, a client that merges every delta holds what a fresh one gets."""
    have, r = {}, sync(owner)

    def merge():
        nonlocal r
        r = sync(owner, r)
        assert not r["reset"]
        for t in r["tasks"]:
            have[t["id"]] = t
        for i in r["gone"]:
            have.pop(i, None)
        assert have == {t["id"]: t for t in sync(owner)["tasks"]}

    rep = add(owner, "every day", due=(datetime.now(UTC) + timedelta(days=1)).isoformat(), repeat="daily")
    parent = add(owner, "parent", tags=["x"])
    kid = add(owner, "kid", parentId=parent["id"])
    one = add(owner, "just once")
    merge()
    owner.post(f"/api/tasks/{rep['id']}/done")  # the next round arrives as this one leaves
    merge()
    owner.post("/api/tasks/bulk", json={"action": "priority", "priority": 1, "ids": [one["id"], kid["id"]]})
    merge()
    owner.delete(f"/api/tasks/{parent['id']}")  # its sub-task moves up
    merge()
    partner.post("/api/contacts", json={"member": owner.get("/api/me").json()["user"]["name"]})
    given = owner.post(f"/api/tasks/{one['id']}/give", json={"to": "pal"})
    assert given.status_code == 200, given.text
    merge()
    assert have[one["id"]]["given"]["to"] == "pal"
    partner.patch("/api/me", json={"name": "buddy"})
    merge()
    assert have[one["id"]]["given"]["to"] == "buddy"
    offer = partner.get("/api/offers?status=pending").json()[0]
    partner.post(f"/api/offers/{offer['id']}/decline", json={})
    merge()
    assert have[one["id"]]["given"] is None
    label = owner.get("/api/labels").json()
    if label:
        owner.delete(f"/api/labels/{label[0]['id']}")
        merge()


def test_a_member_syncs_only_their_own(owner, partner):
    mine = sync(owner)
    add(partner, "secret")
    n = sync(owner, mine)
    assert n["tasks"] == [] and n["gone"] == [] and n["token"] == mine["token"]
    assert [t["title"] for t in sync(partner)["tasks"]] == ["secret"]


@pytest.mark.parametrize("since", ["nonsense", "deadbeef.3", "BOOT.999999", "BOOT.", "BOOT.-1"])
def test_a_token_that_means_nothing_gets_everything(owner, since):
    add(owner)
    r = owner.get("/api/sync", params={"since": since.replace("BOOT", BOOT)}).json()
    assert r["reset"] and len(r["tasks"]) == 1


def test_more_than_a_thousand_tasks(owner, store):
    uid = owner.get("/api/me").json()["user"]["id"]
    with store.tx():
        for i in range(1100):
            store.run("INSERT INTO tasks (user_id, title, points, tags, created) VALUES (?, ?, 100, '[]', '2026-01-01T00:00:00+00:00')",
                      uid, f"t{i}")
    assert len(sync(owner)["tasks"]) == 1100
    assert len(owner.get("/api/tasks?status=active&limit=5000").json()) == 1000


@pytest.mark.parametrize("path", ["/api/sync", "/api/summary", "/api/tasks", "/api/structure", "/api/facets"])
def test_nothing_new_is_a_304_before_any_work(owner, partner, path):
    r = owner.get(path)
    tag = r.headers["etag"]
    for _ in range(3):  # the first read of a minute may straddle it
        again = owner.get(path, headers={"If-None-Match": tag})
        if again.status_code == 304:
            break
        tag = again.headers["etag"]
    assert again.status_code == 304 and not again.content
    assert partner.get(path, headers={"If-None-Match": tag}).status_code == 200  # never someone else's answer
    owner.cookies.clear()
    assert owner.get(path, headers={"If-None-Match": tag}).status_code == 401


def test_a_write_ends_the_304(owner):
    tag = owner.get("/api/tasks").headers["etag"]
    add(owner)
    r = owner.get("/api/tasks", headers={"If-None-Match": tag})
    assert r.status_code == 200 and len(r.json()) == 1


def test_store_keep(store):
    calls = []

    def make():
        calls.append(1)
        return len(calls)

    assert store.keep("k", make) == store.keep("k", make) == 1
    store.set_setting("a", 1)
    assert store.keep("k", make) == 2 and store.setting("a") == 1
    store.set_setting("a", 2)
    assert store.setting("a") == 2
    with pytest.raises(RuntimeError), store.tx():  # what a rolled-back transaction saw is never kept
        store.set_setting("a", 3)
        assert store.setting("a") == 3
        raise RuntimeError
    assert store.setting("a") == 2


def test_the_stream_says_when_something_changed(store):
    async def run():
        s = web.changes(store, lambda: False, check=0.01, keepalive=0.05)
        assert (await anext(s)).startswith("retry:")
        first = await anext(s)
        store.set_setting("a", 1)
        second = await anext(s)
        assert first.startswith(f"data: {BOOT}.") and second != first
        with pytest.raises(StopAsyncIteration):  # the sign-in ended: so does the stream
            await anext(s)
    asyncio.run(run())


def test_the_stream_needs_a_login(client):
    assert client.get("/api/events").status_code == 401


def test_static_files_are_packed_and_the_worker_is_named_after_them(client):
    r = client.get("/app.js")
    assert r.headers["content-encoding"] == "gzip" and r.text == (STATIC / "app.js").read_text()
    plain = client.get("/app.js", headers={"accept-encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.text == r.text
    assert client.get("/app.js", headers={"if-none-match": r.headers["etag"]}).status_code == 304
    sw = client.get("/sw.js").text
    assert "__VERSION__" not in sw and 'const CACHE = "bounty-' in sw


def test_the_workers_name_changes_with_any_file(tmp_path):
    (tmp_path / "a.js").write_text("1")
    s = web.Static(directory=tmp_path)
    one = s.version()
    (tmp_path / "a.js").write_text("2")
    assert s.version() != one


def test_bulk_edit_with_each_task_its_own_fields(owner):
    a, b = add(owner, "a"), add(owner, "b")
    r = owner.post("/api/tasks/bulk", json={"action": "edit", "ids": [a["id"], b["id"]], "fieldsById": {
        str(a["id"]): {"points": 3}, str(b["id"]): {"points": 8}}}).json()
    assert [x["task"]["points"] for x in r["results"]] == [3, 8]
    r = owner.post("/api/tasks/bulk", json={"action": "edit", "ids": [a["id"]], "fieldsById": {}}).json()
    assert r["failed"] == 1


def test_nesting_in_bulk_as_a_drop_does(owner):
    """The web app nests with one bulk move, and shows it before the answer: both must agree on where it lands."""
    p = owner.post("/api/projects", json={"name": "Home"}).json()
    parent = add(owner, "parent", projectId=p["id"])
    kids = [add(owner, "a"), add(owner, "b")]
    r = owner.post("/api/tasks/bulk", json={"action": "move", "ids": [k["id"] for k in kids], "parentId": parent["id"]}).json()
    assert all(x["ok"] for x in r["results"]), r
    now = {t["id"]: t for t in sync(owner)["tasks"]}
    assert [(now[k["id"]]["parentId"], now[k["id"]]["projectId"]) for k in kids] == [(parent["id"], p["id"])] * 2
