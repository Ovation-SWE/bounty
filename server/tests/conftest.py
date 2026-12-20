import httpx
import pytest
from fastapi.testclient import TestClient

from bounty import notify
from bounty.app import create_app

notify.BACKGROUND = False


@pytest.fixture(autouse=True)
def no_week_prompt(request, monkeypatch):
    """The scheduler's "plan the week" prompt (comeback.week_prompt) fires at the real time: on the review day after
    6pm and on the 1st of the month. Tests that tick the scheduler and count what was sent would fail then, so it's
    off here; test_comeback.py tests the prompt itself."""
    if request.module.__name__.endswith("test_comeback"):
        return
    from bounty import comeback
    monkeypatch.setattr(comeback, "week_prompt", lambda store, when=None: 0)


@pytest.fixture
def ntfy_log(monkeypatch):
    sent = []

    def handler(request: httpx.Request):
        # Any scheduler tick at the real time may also send the "plan the week" prompt (comeback.week_prompt: the
        # review day after 6pm, or the 1st of the month), so tests that compare what was sent would fail on those
        # days. test_comeback.py tests the prompt directly; it is left out of the log here.
        if (request.headers.get("title") or "").startswith("A fresh start for the"):
            return httpx.Response(200)
        sent.append({"url": str(request.url), "body": request.content.decode(), "title": request.headers.get("title")})
        return httpx.Response(200)

    monkeypatch.setattr(notify, "transport", httpx.MockTransport(handler))
    return sent


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path / "bounty.db", run_scheduler=False)


@pytest.fixture
def store(app):
    return app.state.store


@pytest.fixture
def client(app):
    return TestClient(app)


def login(app, name, password):
    c = TestClient(app)
    r = c.post("/api/login", json={"name": name, "password": password})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def owner(app):
    c = TestClient(app)
    r = c.post("/api/setup", json={"name": "me", "password": "owner-pass"})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def partner(app, owner):
    """A second member, "pal", the admin's ("me") accountability partner: the old owner and partner."""
    r = owner.post("/api/users", json={"name": "pal", "password": "partner-pass"})
    assert r.status_code == 200, r.text
    accept_all(app)
    return login(app, "pal", "partner-pass")


def accept_all(app):
    """Every pending partner request is accepted (quietly: the tests that check the request flow use the API)."""
    app.state.store.run("UPDATE partners SET accepted = created WHERE accepted IS NULL")


def member(app, admin, name, partner=None):
    """Add a member (as the admin) and log in as them; optionally name their accountability partner."""
    r = admin.post("/api/members", json={"name": name, "password": f"{name}-pass-1"})
    assert r.status_code == 200, r.text
    c = login(app, name, f"{name}-pass-1")
    if partner:
        assert c.put("/api/partner", json={"partner": partner}).status_code == 200
        accept_all(app)
    return c


def contact(c, name):
    """Let `name` offer `c` tasks."""
    assert c.post("/api/contacts", json={"member": name}).status_code == 200


def uid(c):
    return c.get("/api/me").json()["user"]["id"]


def topic(c, name):
    """Point a member's ntfy notifications at `name`."""
    assert c.patch("/api/settings", json={"ntfyTopic": name}).status_code == 200


def pair_app(owner, client, name="Narrate"):
    p = client.post("/api/v1/pair", json={"name": name}).json()
    assert client.post(f"/api/v1/pair/{p['pairId']}/claim").json() == {"status": "pending"}
    assert owner.post("/api/apps/approve", json={"code": p["code"]}).status_code == 200
    got = client.post(f"/api/v1/pair/{p['pairId']}/claim").json()
    return got["token"]
