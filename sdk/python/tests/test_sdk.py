"""The SDK against a real in-process Bounty server."""

import httpx
import pytest
from fastapi.testclient import TestClient

from bounty import notify
from bounty.app import create_app
from bounty_sdk import Bounty, FileStore, Meter, NotPaired

notify.BACKGROUND = False


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def server(tmp_path):
    app = create_app(tmp_path / "b.db", run_scheduler=False)
    owner = TestClient(app)
    owner.post("/api/setup", json={"name": "me", "password": "owner-pass"})
    return app, owner


def earn(owner, pts):
    t = owner.post("/api/tasks", json={"title": "t", "points": pts}).json()
    owner.post(f"/api/tasks/{t['id']}/done")


def online(b, app):
    b._http = TestClient(app)


def offline(b):
    def boom(request):
        raise httpx.ConnectError("down", request=request)
    b._http = httpx.Client(base_url="http://bounty", transport=httpx.MockTransport(boom))


def paired(server, tmp_path, store=None):
    app, owner = server
    b = Bounty("http://testserver", store=store or FileStore(tmp_path / "sdk.json"), device="test")
    online(b, app)
    p = b.pair("Test App")
    assert p.poll() is None
    owner.post("/api/apps/approve", json={"code": p.code})
    assert p.wait(timeout=1).startswith("bty_app_")
    assert b.paired
    return b


def test_unpaired(server):
    app, _ = server
    b = Bounty("http://testserver")
    online(b, app)
    with pytest.raises(NotPaired):
        b.wallet()
    b.token = "bty_app_nope"
    with pytest.raises(NotPaired):
        b.wallet()


def test_hard_gate_at_zero(server, tmp_path):
    b = paired(server, tmp_path)
    assert b.can_spend() is False
    earn(server[1], 10)
    assert b.can_spend() is True


def test_spend_and_idempotent_flush(server, tmp_path):
    b = paired(server, tmp_path)
    earn(server[1], 10)
    w = b.spend(2.5, "listening")
    assert w.balance == 7.5 and w.queued == 0 and not w.offline


def test_offline_queue_reconciles_once(server, tmp_path):
    app, owner = server
    store = FileStore(tmp_path / "sdk.json")
    b = paired(server, tmp_path, store)
    earn(owner, 5)
    assert b.wallet().balance == 5
    offline(b)
    w = b.spend(2, "listening")
    assert w.offline and w.queued == 2 and w.available == 3 and w.can_spend
    w = b.spend(4, "listening")
    assert w.available == -1 and not w.can_spend
    assert b.can_spend() is False  # the cached balance decides offline

    # a new process with the same store sends the queue on reconnect
    b2 = Bounty("http://testserver", b.token, store=FileStore(tmp_path / "sdk.json"))
    online(b2, app)
    w = b2.wallet()
    assert w.balance == -1 and w.queued == 0 and not w.offline
    assert b2.flush().balance == -1  # nothing sent twice
    assert owner.get("/api/wallet").json()["balance"] == -1


def test_no_cache_offline_means_no(tmp_path):
    b = Bounty("http://testserver", "bty_app_x", store=FileStore(tmp_path / "none.json"))
    offline(b)
    assert b.wallet() is None
    assert b.can_spend() is False


def test_meter_batches_and_exhausts(server, tmp_path):
    app, owner = server
    b = paired(server, tmp_path)
    earn(owner, 1)  # 1 point = 3 minutes at minutes_per_point=3
    clock = Clock()
    hits = []
    m = Meter(b, minutes_per_point=3, item="listening", flush_every=60, on_exhausted=lambda: hits.append(1),
              clock=clock)
    assert m.start()
    for _ in range(11):  # 55 s: below flush_every, nothing sent yet
        clock.t += 5
        m.update()
    assert owner.get("/api/wallet").json()["balance"] == 1
    clock.t += 5
    m.update()  # 60 s: flushed
    assert owner.get("/api/wallet").json()["balance"] == pytest.approx(0.67)
    while not hits and clock.t < 1000:
        clock.t += 5
        m.update()
    assert hits == [1] and not m.running
    assert 180 <= clock.t <= 185
    assert owner.get("/api/wallet").json()["balance"] <= 0.01
    assert m.start() is False and hits == [1]  # still exhausted: start refuses, callback not repeated


def test_meter_tick_mode(server, tmp_path):
    app, owner = server
    b = paired(server, tmp_path)
    earn(owner, 10)
    clock = Clock()
    m = Meter(b, points_per_minute=1, clock=clock)
    m.tick(30)
    m.tick(30)
    m.stop()
    assert owner.get("/api/wallet").json()["balance"] == 9


def test_meter_rate_validation(tmp_path):
    b = Bounty("http://x")
    with pytest.raises(ValueError):
        Meter(b)
    with pytest.raises(ValueError):
        Meter(b, minutes_per_point=3, points_per_minute=1)


def test_proxy_503_is_offline_and_prefix(tmp_path):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(503, json={"detail": "Bounty unreachable"})

    b = Bounty("http://app", "x", store=FileStore(tmp_path / "s.json"), prefix="/api/bounty",
               transport=httpx.MockTransport(handler))
    assert b.spend(1, "a") is None
    assert len(b.store.load()["queue"]) == 1
    assert seen == ["/api/bounty/spend"]


def allowance_on(owner, **more):
    assert owner.put("/api/allowance/settings", json={"allowanceMode": True, **more}).status_code == 200


def test_allowance_first_gate_and_usage(server, tmp_path):
    app, owner = server
    b = paired(server, tmp_path)
    a = b.allowance()
    assert a.enabled is False and a.gate == {"allow": False, "reason": "noPoints", "paid": True}
    allowance_on(owner)
    a = b.allowance()
    assert a.enabled and a.remaining_min == 120 and a.price_factor == 1.0
    assert b.gate() == {"allow": True, "reason": "allowance", "paid": False}
    a = b.report_usage(300, "listening", key="u1")
    assert a.used_min == 5
    b.report_usage(300, "listening", key="u1")  # a retry counts once
    assert b.allowance().used_min == 5
    b.report_usage(116 * 60, "listening")
    assert b.gate() == {"allow": False, "reason": "allowanceUsed", "paid": False}
    earn(owner, 3)
    assert b.gate() == {"allow": True, "reason": "points", "paid": True}
    assert owner.get("/api/wallet").json()["balance"] == 3  # usage never touches the ledger


def test_allowance_offline_queue(server, tmp_path):
    app, owner = server
    allowance_on(owner)
    b = paired(server, tmp_path)
    b.allowance()
    offline(b)
    a = b.report_usage(240, "listening")
    assert a.offline and a.queued_min == 4 and a.remaining_min == 116
    a = b.report_usage(117 * 60, "listening")
    assert a.remaining_min == 0 and b.gate() == {"allow": False, "reason": "allowanceUsed", "paid": False}
    b2 = Bounty("http://testserver", b.token, store=FileStore(tmp_path / "sdk.json"))
    online(b2, app)
    a = b2.allowance()
    assert a.queued_min == 0 and not a.offline and a.used_min == 121
    assert len(owner.get("/api/allowance/usage").json()) == 2


def test_allowance_past_valid_until_assumes_no_minutes(server, tmp_path):
    app, owner = server
    allowance_on(owner)
    b = paired(server, tmp_path)
    b.allowance()
    s = b.store.load()
    s["allowance"]["validUntil"] = "2000-01-01T00:00:00Z"
    b.store.save(s)
    a = b.cached_allowance()
    assert a.expired and a.remaining_min == 0 and a.gate["allow"] is False
