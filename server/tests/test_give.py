"""Giving a task you already have (give.py): an offer or a board post from it; it leaves your list once taken."""

from conftest import contact, member


def task(c, **kw):
    r = c.post("/api/tasks", json={"title": "Fix the bike", "points": 30, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def mine(c):
    return {t["id"]: t for t in c.get("/api/tasks").json()}


def test_give_to_a_member_hands_the_task_over_on_accept(owner, partner):
    contact(partner, "me")  # pal lets me offer them tasks
    t = task(owner, tags="bike", due="2027-01-05T18:00:00Z", penalty=5)
    r = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "Pal"})  # any case
    assert r.status_code == 200, r.text
    o = r.json()["offer"]
    assert (o["title"], o["points"], o["tags"], o["due"], o["penalty"], o["sourceTaskId"]) == \
        ("Fix the bike", 30, ["bike"], t["due"], 0, t["id"])  # my penalty isn't theirs
    assert r.json()["task"]["given"] == {"kind": "offer", "id": o["id"], "to": "pal"}
    assert mine(owner)[t["id"]]["given"]["to"] == "pal"  # still mine, marked
    assert owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal"}).status_code == 409  # once at a time

    got = partner.post(f"/api/offers/{o['id']}/accept").json()["task"]
    assert got["offeredBy"] == "me" and got["points"] == 30
    assert t["id"] not in mine(owner)  # gone from my list
    kinds = [e["kind"] for e in owner.get("/api/activity").json()]
    assert "given" in kinds and "handed over" in kinds


def test_declined_or_withdrawn_gift_stays_yours(owner, partner):
    contact(partner, "me")
    t = task(owner)
    o = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal"}).json()["offer"]
    partner.post(f"/api/offers/{o['id']}/decline", json={"note": "busy"})
    assert mine(owner)[t["id"]]["given"] is None
    o = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal"}).json()["offer"]
    owner.post(f"/api/offers/{o['id']}/withdraw")
    assert mine(owner)[t["id"]]["status"] == "open" and mine(owner)[t["id"]]["given"] is None


def test_finishing_or_deleting_the_task_takes_the_gift_back(owner, partner):
    contact(partner, "me")
    t = task(owner)
    o = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal"}).json()["offer"]
    assert owner.post(f"/api/tasks/{t['id']}/done").status_code == 200
    r = partner.post(f"/api/offers/{o['id']}/accept")
    assert r.status_code == 409 and "took this back" in r.json()["detail"]
    assert partner.get("/api/tasks").json() == []
    assert [x["status"] for x in partner.get("/api/offers").json()] == ["withdrawn"]

    t2 = task(owner, title="Paint the fence")
    o2 = owner.post(f"/api/tasks/{t2['id']}/give", json={"to": "pal"}).json()["offer"]
    assert owner.delete(f"/api/tasks/{t2['id']}").status_code == 200
    assert next(x for x in partner.get("/api/offers").json() if x["id"] == o2["id"])["status"] == "withdrawn"


def test_give_needs_permission_and_an_open_one_off_task(app, owner, partner):
    t = task(owner)
    r = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal"})
    assert r.status_code == 403  # pal hasn't added me
    assert owner.post(f"/api/tasks/{t['id']}/give", json={"to": "me"}).status_code == 403
    assert owner.post(f"/api/tasks/{t['id']}/give", json={"to": "nobody"}).status_code == 404
    assert owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal", "points": 3}).status_code == 400
    rep = task(owner, title="Water plants", due="2027-01-05T18:00:00Z", repeat="daily")
    contact(partner, "me")
    assert owner.post(f"/api/tasks/{rep['id']}/give", json={"to": "pal"}).status_code == 400
    # someone else's task: no such task
    pt = task(partner, title="pal's own")
    assert owner.post(f"/api/tasks/{pt['id']}/give", json={"to": "pal"}).status_code == 404


def test_give_to_anyone_posts_it_and_the_claim_hands_it_over(app, owner, partner):
    contact(partner, "me")  # pal sees my posts
    t = task(owner)
    r = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "anyone"}).json()
    post = r["post"]
    assert post["sourceTaskId"] == t["id"] and r["task"]["given"] == {"kind": "post", "id": post["id"], "to": "anyone"}
    assert [p["id"] for p in partner.get("/api/board").json()["open"]] == [post["id"]]
    got = partner.post(f"/api/board/{post['id']}/claim").json()["task"]
    assert got["offeredBy"] == "me"
    assert t["id"] not in mine(owner)


def test_claiming_your_own_gift_post_takes_it_back(owner):
    t = task(owner)
    post = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "anyone"}).json()["post"]
    r = owner.post(f"/api/board/{post['id']}/claim").json()
    assert r["post"]["status"] == "withdrawn" and r["task"]["id"] == t["id"]
    assert len(mine(owner)) == 1 and mine(owner)[t["id"]]["given"] is None


def test_a_shared_project_carries_over_and_needs_no_contact(app, owner, partner):
    p = owner.post("/api/projects", json={"name": "House"}).json()
    r = owner.post(f"/api/projects/{p['id']}/members", json={"member": "pal"})
    assert r.status_code == 200, r.text
    t = task(owner, projectId=p["id"])
    o = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal"})
    assert o.status_code == 200, o.text
    assert o.json()["offer"]["projectId"] == p["id"]
    got = partner.post(f"/api/offers/{o.json()['offer']['id']}/accept").json()["task"]
    assert got["projectId"] == p["id"]


def test_a_private_project_name_stays_private(owner, partner):
    contact(partner, "me")
    p = owner.post("/api/projects", json={"name": "Secret plans"}).json()
    t = task(owner, projectId=p["id"])
    o = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal"}).json()["offer"]
    assert o["project"] == "" and o["projectId"] is None


def test_parse_reads_who_its_for(app, owner, partner):
    contact(partner, "me")
    member(app, owner, "Sam Lee")
    r = owner.post("/api/parse", json={"text": "fix bike +pal 20p +30m"}).json()
    assert (r["title"], r["to"], r["toName"], r["points"]) == ("fix bike", "pal", "pal", 20)
    assert "toError" not in r and r["due"] is not None
    r = owner.post("/api/parse", json={"text": "mow lawn +anyone"}).json()
    assert (r["title"], r["toId"], r["toName"]) == ("mow lawn", None, "anyone")
    r = owner.post("/api/parse", json={"text": "mow lawn +sam"}).json()
    assert r["toName"] == "Sam Lee" and "hasn't added you" in r["toError"]
    r = owner.post("/api/parse", json={"text": "mow lawn +zed"}).json()
    assert r["toError"] == "No member called zed."


def test_a_retried_give_counts_once(owner, partner):
    contact(partner, "me")
    t = task(owner)
    a = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal", "idem_key": "k1"}).json()
    b = owner.post(f"/api/tasks/{t['id']}/give", json={"to": "pal", "idem_key": "k1"})
    assert b.status_code == 200 and b.json()["offer"]["id"] == a["offer"]["id"]


def test_a_captured_line_for_someone_is_given(owner, partner):
    contact(partner, "me")
    r = owner.post("/api/capture", json={"text": "fix bike +pal 20p !3"}).json()
    assert r["offer"]["title"] == "fix bike" and r["offer"]["penalty"] == 3 and r["task"]["given"]["to"] == "pal"
    r = owner.post("/api/capture", json={"text": "mow lawn +anyone 10p"}).json()
    assert r["post"]["title"] == "mow lawn"
    # can't go to them: it waits in the inbox as typed
    r = owner.post("/api/capture", json={"text": "wash car +zed 5p"}).json()
    assert r["task"] is None and r["text"] == "wash car +zed 5p"
    r = owner.post("/api/capture", json={"text": "water plants daily +pal 5p"}).json()
    assert r["task"] is None


def test_assist_knows_who_you_can_give_to(app, owner, partner, monkeypatch):
    import httpx

    from bounty import ai
    contact(partner, "me")
    member(app, owner, "Zoe")  # hasn't added me: not listed
    owner.patch("/api/ai", json={"key": "sk-ant-test-0123456789"})
    text = owner.post("/api/ai/assist", json={"text": "ask pal to fix the bike", "preview": True}).json()[
        "request"]["body"]["messages"][0]["content"]
    assert "People you can give tasks to: pal\n" in text
    reply = {"tasks": [{"line": "Fix the bike +pal 20p"}, {"line": "Mow +anyone 5p"}, {"line": "Nap +Zoe 5p"}],
             "note": ""}
    monkeypatch.setattr(ai, "transport", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "m", "type": "message", "role": "assistant", "stop_reason": "end_turn",
        "content": [{"type": "text", "text": __import__("json").dumps(reply)}]})))
    got = owner.post("/api/ai/assist", json={"text": "x"}).json()["proposals"]
    assert [p["becomes"] for p in got] == ["offer", "post", "inbox"]
    assert got[2]["parsed"]["toError"]
