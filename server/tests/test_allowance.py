"""P5 of pressure and recovery: the daily allowance (allowance.py), pauses, usage and the app-facing gate."""

from datetime import timedelta

from conftest import pair_app

from bounty import allowance, scheduler
from bounty.db import iso, now


def on(c, **more):
    r = c.put("/api/allowance/settings", json={"allowanceMode": True, **more})
    assert r.status_code == 200, r.text


def bearer(client, token):
    return {"Authorization": f"Bearer {token}"}


def test_no_tasks_is_the_full_allowance(owner):
    on(owner)
    st = owner.get("/api/allowance").json()
    assert st["enabled"] and st["budgetMin"] == 120 and st["remainingMin"] == 120 and st["band"] == "open"
    assert st["binding"] == [] and [f["inDays"] for f in st["forecast"]] == [1, 3, 7, 14]
    assert owner.get("/api/summary").json()["allowance"] == {"remainingMin": 120, "load": 0, "band": "open"}


def test_off_by_default_and_the_summary_stays_null(owner):
    assert owner.get("/api/allowance").json()["enabled"] is False
    assert owner.get("/api/summary").json()["allowance"] is None


def test_tight_deadline_lowers_and_explains(owner):
    on(owner)
    owner.post("/api/tasks", json={"title": "thesis", "points": 5, "effort": 600, "due": iso(now() + timedelta(days=2))})
    st = owner.get("/api/allowance").json()
    assert st["budgetMin"] < 120 and st["binding"][0]["title"] == "thesis" and st["load"] > 0
    assert st["band"] in ("tight", "floor")


def test_within_a_day_the_budget_only_rises(owner, store):
    on(owner)
    t = owner.post("/api/tasks", json={"title": "thesis", "points": 5, "effort": 600,
                                       "due": iso(now() + timedelta(days=2))}).json()
    low = owner.get("/api/allowance").json()["budgetMin"]
    # more work appears: the budget doesn't fall today
    owner.post("/api/tasks", json={"title": "more", "points": 5, "effort": 900, "due": iso(now() + timedelta(days=1))})
    assert owner.get("/api/allowance").json()["budgetMin"] == low
    # finishing raises it at once
    owner.post(f"/api/tasks/{t['id']}/complete")
    assert owner.get("/api/allowance").json()["budgetMin"] >= low


def test_across_days_it_falls_by_at_most_max_drop(owner, store):
    on(owner)
    me = owner.get("/api/me").json()["user"]["id"]
    owner.post("/api/tasks", json={"title": "late", "points": 5, "effort": 900, "due": iso(now() - timedelta(hours=1))})
    yesterday = (now() - timedelta(days=1)).date().isoformat()
    store.run("INSERT INTO allowance_days (user_id, day, budget_min, load, computed_at) VALUES (?, ?, 120, 0, ?)",
              me, yesterday, iso())
    st = owner.get("/api/allowance").json()
    assert st["budgetMin"] == 90  # 120 less 25%, not the floor of 20 the load alone would give


def test_work_session_gives_time_back_up_to_the_cap(owner, store):
    on(owner)
    t = owner.post("/api/tasks", json={"title": "thesis", "points": 5}).json()
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 25}).json()
    store.run("UPDATE work_sessions SET started = ? WHERE id = ?", iso(now() - timedelta(minutes=26)), w["id"])
    r = owner.post(f"/api/work/{w['id']}/stop", json={}).json()
    assert r["reliefMin"] == 26
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 25}).json()
    store.run("UPDATE work_sessions SET started = ? WHERE id = ?", iso(now() - timedelta(minutes=26)), w["id"])
    assert owner.post(f"/api/work/{w['id']}/stop", json={}).json()["reliefMin"] == 4  # the 30-minute cap
    st = owner.get("/api/allowance").json()
    assert st["bonusMin"] == 30 and st["remainingMin"] == st["budgetMin"] + 30


def test_no_relief_with_the_allowance_off(owner, store):
    t = owner.post("/api/tasks", json={"title": "thesis", "points": 5}).json()
    w = owner.post(f"/api/tasks/{t['id']}/start", json={"minutes": 5}).json()
    store.run("UPDATE work_sessions SET started = ? WHERE id = ?", iso(now() - timedelta(minutes=6)), w["id"])
    assert owner.post(f"/api/work/{w['id']}/stop", json={}).json()["reliefMin"] == 0


def test_usage_counts_once_and_is_always_accepted(owner, client):
    on(owner)
    token = pair_app(owner, client)
    h = bearer(client, token)
    r = client.post("/api/v1/usage", headers=h, json={"item": "listening", "seconds": 600, "idem_key": "a"})
    assert r.status_code == 200 and r.json()["recorded"] == 1 and r.json()["usedMin"] == 10
    r = client.post("/api/v1/usage", headers=h, json={"usage": [
        {"item": "listening", "seconds": 600, "idem_key": "a"},
        {"item": "listening", "seconds": 200 * 60, "idem_key": "b"}]}).json()
    assert r["recorded"] == 1 and r["usedMin"] == 210 and r["remainingMin"] == 0  # past the budget: still accepted
    assert client.post("/api/v1/usage", headers=h, json={"seconds": 60}).status_code == 400  # no idem_key
    rows = owner.get("/api/allowance/usage").json()
    assert len(rows) == 2 and rows[0]["app"]["name"] == "Narrate"
    assert owner.get("/api/wallet").json()["balance"] == 0  # usage never touches the ledger


def test_v1_allowance_hides_task_titles(owner, client):
    on(owner)
    owner.post("/api/tasks", json={"title": "secret thesis", "points": 5, "effort": 600,
                                   "due": iso(now() + timedelta(days=1))})
    token = pair_app(owner, client)
    r = client.get("/api/v1/allowance", headers=bearer(client, token))
    assert r.status_code == 200
    body = r.json()
    assert "secret" not in r.text and "thesis" not in r.text
    assert set(body) >= {"day", "budgetMin", "usedMin", "remainingMin", "band", "message", "validUntil", "gate"}
    assert body["priceFactor"] > 1  # rises with pressure
    assert body["bundles"] == []


def test_the_gate(owner, client, store):
    token = pair_app(owner, client)
    h = bearer(client, token)
    me = owner.get("/api/me").json()["user"]["id"]
    # off: the old rule, balance above 0
    g = client.get("/api/v1/allowance", headers=h).json()["gate"]
    assert g == {"allow": False, "reason": "noPoints", "paid": True}
    assert client.get("/api/v1/wallet", headers=h).json()["canSpend"] is False
    on(owner)
    # on: debt doesn't lock apps (gateOnDebt off), minutes do
    g = client.get("/api/v1/allowance", headers=h).json()["gate"]
    assert g == {"allow": True, "reason": "allowance", "paid": False}
    assert client.get("/api/v1/wallet", headers=h).json()["canSpend"] is True
    client.post("/api/v1/usage", headers=h, json={"seconds": 121 * 60, "idem_key": "x"})
    g = client.get("/api/v1/allowance", headers=h).json()["gate"]
    assert g == {"allow": False, "reason": "allowanceUsed", "paid": False}
    assert client.get("/api/v1/wallet", headers=h).json()["canSpend"] is False
    # points buy more once the minutes are used
    from bounty import ledger
    ledger.record(store, me, "adjust", 10, note="test")
    g = client.get("/api/v1/allowance", headers=h).json()["gate"]
    assert g == {"allow": True, "reason": "points", "paid": True}
    on(owner, pointsExtend=False)
    assert client.get("/api/v1/allowance", headers=h).json()["gate"]["allow"] is False
    assert "priceFactor" not in client.get("/api/v1/allowance", headers=h).json()
    on(owner, gateOnDebt=True, pointsExtend=True)
    ledger.record(store, me, "adjust", -20, note="test")
    assert client.get("/api/v1/allowance", headers=h).json()["gate"]["reason"] == "debt"


def test_app_tokens_and_user_tokens_stay_apart(owner, client):
    token = pair_app(owner, client)
    assert client.get("/api/allowance", headers=bearer(client, token)).status_code == 403
    assert owner.get("/api/v1/allowance").status_code == 401


def test_pause_is_the_full_allowance_and_tells_the_reviewer(owner, partner, store):
    on(owner)
    owner.post("/api/tasks", json={"title": "late", "points": 5, "effort": 900, "due": iso(now() - timedelta(hours=1))})
    assert owner.get("/api/allowance").json()["budgetMin"] == 20
    r = owner.post("/api/pause", json={"days": 7, "note": "flu"})
    assert r.status_code == 200, r.text
    st = owner.get("/api/allowance").json()
    assert st["budgetMin"] == 120 and st["pausedUntil"] == r.json()["last"] and st["band"] == "open"
    notes = partner.get("/api/notifications").json()
    assert any("hard week" in n["title"] for n in (notes["items"] if isinstance(notes, dict) else notes))
    assert owner.get("/api/wallet").json()["balance"] == 0
    assert owner.post("/api/pause", json={"days": 3}).status_code == 409  # one at a time
    assert owner.delete("/api/pause").json()["ended"] == 1
    assert owner.get("/api/pause").json() == []  # it started today, so it's gone
    assert owner.post("/api/pause", json={"days": 15}).status_code == 400
    me = owner.get("/api/me").json()["user"]["id"]
    d = now().date()
    store.run("INSERT INTO pauses (user_id, first_day, last_day, created) VALUES (?, ?, ?, ?)", me,
              (d - timedelta(days=12)).isoformat(), (d - timedelta(days=3)).isoformat(), iso())
    assert owner.post("/api/pause", json={"days": 5}).status_code == 409  # 10 + 5 days in 30
    assert owner.post("/api/pause", json={"days": 4}).status_code == 200


def test_a_reviewer_reads_a_members_allowance(owner, partner):
    on(owner)
    me = owner.get("/api/me").json()["user"]["id"]
    assert partner.get(f"/api/allowance?member={me}").json()["budgetMin"] == 120
    pal = partner.get("/api/me").json()["user"]["id"]
    assert owner.get(f"/api/allowance?member={pal}").status_code == 403


def test_heads_up_once_per_deadline(owner, store):
    on(owner)
    owner.post("/api/tasks", json={"title": "thesis", "points": 5, "effort": 900, "due": iso(now() + timedelta(days=5))})
    t = now()
    assert allowance.heads_up(store, t) == 1
    assert allowance.heads_up(store, t + timedelta(hours=2)) == 0  # the same deadline
    notes = [n["title"] for n in store.all("SELECT title FROM notifications")]
    assert any(n.startswith("Things get tighter from") and "thesis" in n for n in notes)


def test_scheduler_runs_the_heads_up(owner, store):
    on(owner)
    owner.post("/api/tasks", json={"title": "thesis", "points": 5, "effort": 900, "due": iso(now() + timedelta(days=5))})
    scheduler.tick(store, now())
    assert store.one("SELECT COUNT(*) AS n FROM notifications WHERE title LIKE 'Things get tighter%'")["n"] == 1


def test_snapshot_is_kept_for_calibration(owner, store):
    on(owner)
    owner.post("/api/tasks", json={"title": "thesis", "points": 5, "effort": 300, "due": iso(now() + timedelta(days=2))})
    owner.get("/api/allowance")
    import json
    snap = json.loads(store.one("SELECT snapshot FROM allowance_days")["snapshot"])
    assert snap["items"] and snap["deadline"]
