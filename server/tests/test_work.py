"""P3 of pressure and recovery: work sessions (work.py) and the AI first step."""

import json
from datetime import timedelta

import httpx

from bounty import ai, scheduler
from bounty.db import iso, now


def test_start_stop_and_one_at_a_time(owner, store):
    t = owner.post("/api/tasks", json={"title": "thesis", "points": 5}).json()
    u = owner.post("/api/tasks", json={"title": "other", "points": 5}).json()
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 5}).json()
    assert w["running"] and w["plannedMin"] == 5 and w["alreadyRunning"] is False and w["title"] == "thesis"
    again = owner.post(f"/api/tasks/{u['id']}/start", json={"minutes": 25}).json()
    assert again["alreadyRunning"] and again["id"] == w["id"]
    assert owner.get("/api/work/current").json()["id"] == w["id"]
    r = owner.post(f"/api/work/{w['id']}/stop", json={}).json()  # 0 seconds in: stopped, and that's fine
    assert r["outcome"] == "stopped" and r["minutes"] == 0 and not r["running"]
    assert owner.get("/api/work/current").json() is None
    assert owner.get(f"/api/tasks/{t['id']}").json()["workedMin"] == 0
    assert owner.get("/api/wallet").json()["balance"] == 0  # sessions never touch the ledger
    assert owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 7}).status_code == 400


def test_minutes_count_and_feed_progress(owner, store):
    t = owner.post("/api/tasks", json={"title": "thesis", "points": 5}).json()
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 15}).json()
    store.run("UPDATE work_sessions SET started = ? WHERE id = ?", iso(now() - timedelta(minutes=16)), w["id"])
    r = owner.post(f"/api/work/{w['id']}/stop", json={}).json()
    assert r["outcome"] == "done" and r["minutes"] == 16
    assert owner.get(f"/api/tasks/{t['id']}").json()["workedMin"] == 16
    kinds = [a["kind"] for a in owner.get(f"/api/tasks/{t['id']}/activity").json()]
    assert "started" in kinds and "stopped" in kinds
    assert owner.get("/api/work").json()[0]["minutes"] == 16


def test_the_scheduler_expires_forgotten_sessions(owner, store):
    t = owner.post("/api/tasks", json={"title": "thesis", "points": 5}).json()
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 5}).json()
    scheduler.tick(store, now() + timedelta(minutes=10))
    assert owner.get("/api/work/current").json() is not None
    scheduler.tick(store, now() + timedelta(minutes=21))
    r = owner.get("/api/work").json()[0]
    assert r["id"] == w["id"] and r["outcome"] == "expired" and r["minutes"] == 5


def test_only_the_member_starts_their_task(owner, partner):
    t = owner.post("/api/tasks", json={"title": "thesis", "points": 5}).json()
    assert partner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 5}).status_code == 404
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 5}).json()
    assert partner.post(f"/api/work/{w['id']}/stop", json={}).status_code == 404
    me = owner.get("/api/me").json()["user"]["id"]
    assert partner.get(f"/api/work/current?member={me}").status_code == 403 and w["id"]  # nobody else reads it


def test_ai_first_step_suggests_and_saves_nothing(owner, store, monkeypatch):
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"stop_reason": "end_turn", "content": [
            {"type": "text", "text": json.dumps({"step": "Open the thesis doc   and write one heading"})}]})

    monkeypatch.setattr(ai, "transport", httpx.MockTransport(handler))
    owner.patch("/api/ai", json={"key": "sk-ant-test-0123456789"})
    t = owner.post("/api/tasks", json={"title": "Thesis chapter 2", "points": 5, "notes": "lit review"}).json()
    owner.post("/api/tasks", json={"title": "find sources", "points": 1, "parentId": t["id"]})
    pv = owner.post("/api/ai/first-step", json={"taskId": t["id"], "preview": True}).json()
    assert pv["preview"] and not calls
    sent = pv["request"]["body"]["messages"][0]["content"]
    assert "Thesis chapter 2" in sent and "lit review" in sent and "find sources" in sent and "points" not in sent
    r = owner.post("/api/ai/first-step", json={"taskId": t["id"]}).json()
    assert r["firstStep"] == "Open the thesis doc and write one heading"
    assert calls[0] == pv["request"]["body"]
    assert owner.get(f"/api/tasks/{t['id']}").json()["firstStep"] == ""
