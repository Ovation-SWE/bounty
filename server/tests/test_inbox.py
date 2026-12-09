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


def test_the_inbox_is_the_owners_alone(owner, partner, client):
    assert client.post("/api/capture", json={"text": "x"}).status_code == 401
    assert partner.post("/api/capture", json={"text": "x"}).status_code == 403
    assert partner.get("/api/capture").status_code == 403
