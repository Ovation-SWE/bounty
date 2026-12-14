from datetime import UTC, datetime, timedelta

from bounty import scheduler, summary


def _iso(**kw):
    return (datetime.now(UTC) + timedelta(**kw)).isoformat()


def test_summary_counts_and_badges(owner, partner, store):
    owner.patch("/api/settings", json={"timezone": "UTC"})
    owner.post("/api/tasks", json={"title": "late", "points": 5, "due": _iso(hours=-1)})
    owner.post("/api/tasks", json={"title": "soon", "points": 5, "due": _iso(minutes=1)})
    owner.post("/api/tasks", json={"title": "next week", "points": 5, "due": _iso(days=3)})
    t = owner.post("/api/tasks", json={"title": "undated", "points": 5}).json()
    owner.post(f"/api/tasks/{t['id']}/done")
    owner.post("/api/capture", json={"text": "think about it"})
    partner.post("/api/offers", json={"title": "walk", "points": 3, "to": "me"})  # pal is my partner: pal may offer

    s = owner.get("/api/summary").json()
    c = s["counts"]
    assert c["open"] == 3 and c["overdue"] == 1 and c["upcoming"] == 1
    assert c["today"] in (1, 0)  # "soon" is today unless the test runs a minute before midnight UTC
    assert c["inbox"] == 1 and c["offers"] == 1 and c["needsYou"] == 2 and c["doneToday"] == 1
    assert s["wallet"]["balance"] == 5 and s["wallet"]["pending"] == 0

    p = partner.get("/api/summary").json()["counts"]
    assert p["needsYou"] == 0 and p["inbox"] == 0 and p["offersSent"] == 1 and p["partnerNew"] == 0
    assert p["open"] == 0  # the partner's own lists are empty
    # the partner hears about my missed tasks: one new one once the scheduler marks "late" as failed
    store.run("UPDATE tasks SET due = ? WHERE title = 'late'", _iso(hours=-5))
    scheduler.tick(store)
    p = partner.get("/api/summary").json()["counts"]
    assert p["partnerNew"] == 1 and p["needsYou"] == 1
    me = owner.get("/api/me").json()["user"]["id"]
    assert partner.get("/api/summary", params={"member": me}).status_code == 403


def test_rev_moves_on_writes_only(owner):
    a = owner.get("/api/summary").json()["rev"]
    assert owner.get("/api/summary").json()["rev"] == a
    owner.post("/api/tasks", json={"title": "x", "points": 1})
    assert owner.get("/api/summary").json()["rev"] != a


def test_day_follows_the_members_timezone(owner, store):
    owner.patch("/api/settings", json={"timezone": "America/Denver"})
    me = owner.get("/api/me").json()["user"]["id"]
    start, end = summary.day_bounds(store, me, datetime(2026, 12, 9, 3, 0, tzinfo=UTC))  # 8pm on the 8th in Denver
    assert start == "2026-12-08T07:00:00+00:00" and end == "2026-12-09T07:00:00+00:00"


def test_get_answers_304_when_nothing_changed(owner):
    r = owner.get("/api/summary")
    tag = r.headers["etag"]
    assert owner.get("/api/summary", headers={"If-None-Match": tag}).status_code == 304
    owner.post("/api/tasks", json={"title": "x", "points": 1})
    assert owner.get("/api/summary", headers={"If-None-Match": tag}).status_code == 200


def test_tasks_filter_by_tag_in_sql_and_page(owner):
    for i in range(5):
        owner.post("/api/tasks", json={"title": f"t{i}", "points": 1, "tags": ["a"] if i % 2 else ["b", "c"]})
    assert {t["title"] for t in owner.get("/api/tasks?tag=a").json()} == {"t1", "t3"}
    assert owner.get("/api/facets").json()["tags"] == ["a", "b", "c"]
    page = owner.get("/api/tasks?limit=2&offset=2").json()
    assert len(page) == 2
