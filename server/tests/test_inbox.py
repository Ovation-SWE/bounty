from conftest import uid


def test_capture_then_file_as_a_task(owner):
    a = owner.post("/api/capture", json={"text": "  call   the dentist "}).json()
    assert a["text"] == "call the dentist" and a["status"] == "open"
    assert owner.get("/api/tasks").json() == []  # not a task yet
    assert owner.get("/api/wallet").json()["balance"] == 0

    r = owner.post(f"/api/capture/{a['id']}/file", json={"points": 15, "tags": "calls"}).json()
    assert (r["task"]["title"], r["task"]["points"], r["task"]["tags"]) == ("call the dentist", 15, ["calls"])
    assert r["item"]["status"] == "filed" and r["item"]["taskId"] == r["task"]["id"]
    assert owner.get("/api/capture").json() == []
    assert owner.post(f"/api/capture/{a['id']}/file", json={"points": 5}).status_code == 409


def test_filing_needs_points_and_keeps_the_item_on_failure(owner):
    a = owner.post("/api/capture", json={"text": "pay rent"}).json()
    assert owner.post(f"/api/capture/{a['id']}/file", json={}).status_code == 400
    assert owner.post(f"/api/capture/{a['id']}/file", json={"points": 0}).status_code == 400
    assert [i["id"] for i in owner.get("/api/capture").json()] == [a["id"]]
    assert owner.get("/api/tasks").json() == []
    r = owner.post(f"/api/capture/{a['id']}/file", json={"title": "Pay rent early", "points": 10}).json()
    assert r["task"]["title"] == "Pay rent early"


def test_retried_capture_counts_once(owner):
    first = owner.post("/api/capture", json={"text": "milk", "idem_key": "q1"}).json()
    again = owner.post("/api/capture", json={"text": "milk", "idem_key": "q1"}).json()
    assert first["id"] == again["id"] and len(owner.get("/api/capture").json()) == 1


def test_discard_and_validation(owner):
    assert owner.post("/api/capture", json={"text": "   "}).status_code == 400
    assert owner.get("/api/capture?status=nope").status_code == 400
    a = owner.post("/api/capture", json={"text": "idea"}).json()
    assert owner.delete(f"/api/capture/{a['id']}").json()["status"] == "discarded"
    assert owner.delete(f"/api/capture/{a['id']}").status_code == 409
    assert [i["text"] for i in owner.get("/api/capture?status=discarded").json()] == ["idea"]
    assert owner.post("/api/capture/999/file", json={"points": 1}).status_code == 404


def test_each_member_has_their_own_inbox(owner, partner, client):
    assert client.post("/api/capture", json={"text": "x"}).status_code == 401
    mine = owner.post("/api/capture", json={"text": "mine", "idem_key": "k-1"}).json()
    theirs = partner.post("/api/capture", json={"text": "theirs 5p"}).json()
    assert theirs["task"]["userId"] == uid(partner) and [i["text"] for i in owner.get("/api/capture").json()] == ["mine"]
    assert partner.get("/api/capture").json() == []  # the 5p line became a task on the partner's own list
    assert [t["title"] for t in partner.get("/api/tasks").json()] == ["theirs"] and owner.get("/api/tasks").json() == []
    # nobody files, discards or replays someone else's item
    assert partner.post(f"/api/capture/{mine['id']}/file", json={"points": 1}).status_code == 404
    assert partner.delete(f"/api/capture/{mine['id']}").status_code == 404
    assert partner.post("/api/capture", json={"text": "other", "idem_key": "k-1"}).status_code == 409


def test_a_line_with_points_becomes_a_task_at_once(owner):
    owner.patch("/api/settings", json={"timezone": "America/Denver"})
    r = owner.post("/api/capture", json={"text": "gym mon wed fri 6pm 40p #health", "idem_key": "g1"}).json()
    t = r["task"]
    assert (t["title"], t["points"], t["tags"], t["repeat"]) == ("gym", 40, ["health"], "weekly:MO,WE,FR")
    assert r["status"] == "filed" and r["taskId"] == t["id"]
    assert owner.get("/api/capture").json() == []
    again = owner.post("/api/capture", json={"text": "gym mon wed fri 6pm 40p #health", "idem_key": "g1"}).json()
    assert again["task"]["id"] == t["id"] and len(owner.get("/api/tasks").json()) == 1


def test_a_line_without_points_waits_and_is_read_when_filed(owner):
    r = owner.post("/api/capture", json={"text": "call dentist tomorrow 9am #calls"}).json()
    assert r["task"] is None and r["text"] == "call dentist tomorrow 9am #calls"
    f = owner.post(f"/api/capture/{r['id']}/file", json={"points": 8}).json()["task"]
    assert (f["title"], f["tags"], f["points"]) == ("call dentist", ["calls"], 8) and f["due"]
    # what you give explicitly wins over what the line says
    r2 = owner.post("/api/capture", json={"text": "email Sam #work"}).json()
    f2 = owner.post(f"/api/capture/{r2['id']}/file", json={"points": 3, "title": "Email Sam about the lease", "tags": "admin"}).json()["task"]
    assert f2["title"] == "Email Sam about the lease" and f2["tags"] == ["admin"]


def test_literal_capture_and_literal_filing_ignore_the_syntax(owner):
    r = owner.post("/api/capture", json={"text": "read chapter 5p tomorrow", "parse": False}).json()
    assert r["task"] is None and r["status"] == "open"
    f = owner.post(f"/api/capture/{r['id']}/file", json={"points": 4, "parse": False}).json()["task"]
    assert f["title"] == "read chapter 5p tomorrow" and f["due"] is None


def test_preview_changes_nothing(owner, partner):
    r = owner.post("/api/parse", json={"text": "gym mon wed fri 6pm 40p"}).json()
    assert r["points"] == 40 and r["repeat"] == "weekly:MO,WE,FR" and r["title"] == "gym"
    assert owner.get("/api/tasks").json() == [] and owner.get("/api/capture").json() == []
    assert partner.post("/api/parse", json={"text": "x 5p"}).json()["points"] == 5  # every member can preview


def test_a_line_that_is_only_points_has_no_title_so_it_waits(owner):
    r = owner.post("/api/capture", json={"text": "40p"}).json()
    assert r["task"] is None and r["status"] == "open"


def test_a_queued_capture_is_read_as_of_when_it_was_typed(owner):
    from datetime import timedelta

    from bounty.db import iso, now

    owner.patch("/api/settings", json={"timezone": "UTC"})
    typed = now() - timedelta(days=2)
    r = owner.post("/api/capture", json={"text": "call mom tomorrow 9am 5p", "at": iso(typed)}).json()
    # "tomorrow" is the day after it was typed, not the day after it arrived
    assert r["task"]["due"].startswith((typed + timedelta(days=1)).date().isoformat())
    assert r["created"] == iso(typed)
    fresh = owner.post("/api/capture", json={"text": "later 5p tomorrow", "at": iso(now() + timedelta(days=3))}).json()
    assert fresh["created"] >= iso(now() - timedelta(seconds=5))  # a time in the future isn't believed
    old = owner.post("/api/capture", json={"text": "ancient", "at": iso(now() - timedelta(days=90))}).json()
    assert old["created"] >= iso(now() - timedelta(seconds=5))
    assert owner.post("/api/capture", json={"text": "x", "at": "yesterday"}).status_code == 400


def test_points_are_suggested_from_your_own_like_tasks(owner, partner):
    for pts in (5, 8, 8):
        owner.post("/api/tasks", json={"title": "Gym", "points": pts})
    partner.post("/api/tasks", json={"title": "Gym", "points": 50})
    partner.post("/api/tasks", json={"title": "Gym", "points": 50})
    r = owner.post("/api/parse", json={"text": "gym tomorrow 6pm"}).json()
    assert r["suggested"] == {"points": 8, "seen": 3, "basis": "same title"}  # never the partner's 50s
    assert owner.post("/api/parse", json={"text": "gym 20p"}).json()["suggested"] is None  # it has points
    assert owner.post("/api/parse", json={"text": "read a book"}).json()["suggested"] is None  # nothing like it

    owner.post("/api/tasks", json={"title": "Call mom about Sunday", "points": 3})
    owner.post("/api/tasks", json={"title": "Call mom", "points": 5})
    r = owner.post("/api/parse", json={"text": "call mom back"}).json()
    assert r["suggested"]["basis"] == "similar titles" and r["suggested"]["points"] == 4

    a = owner.post("/api/capture", json={"text": "gym"}).json()
    item = next(i for i in owner.get("/api/capture").json() if i["id"] == a["id"])
    assert item["suggested"]["points"] == 8
    # only a suggestion: filing still takes the points you give it, and no penalty is ever suggested
    task = owner.post(f"/api/capture/{a['id']}/file", json={"points": 2}).json()["task"]
    assert task["points"] == 2
