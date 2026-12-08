import httpx
import pytest
from fastapi.testclient import TestClient

from bounty import notify
from bounty.app import create_app

notify.BACKGROUND = False


@pytest.fixture
def ntfy_log(monkeypatch):
    sent = []

    def handler(request: httpx.Request):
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
    r = owner.post("/api/users", json={"name": "pal", "password": "partner-pass"})
    assert r.status_code == 200, r.text
    return login(app, "pal", "partner-pass")


def pair_app(owner, client, name="Narrate"):
    p = client.post("/api/v1/pair", json={"name": name}).json()
    assert client.post(f"/api/v1/pair/{p['pairId']}/claim").json() == {"status": "pending"}
    assert owner.post("/api/apps/approve", json={"code": p["code"]}).status_code == 200
    got = client.post(f"/api/v1/pair/{p['pairId']}/claim").json()
    return got["token"]
