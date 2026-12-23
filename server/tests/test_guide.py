"""The in-app guide (guide.py, guide.md, views/guide.js): its text, its links, and each member's progress."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bounty import cli, guide

from conftest import member

STATIC = Path(guide.__file__).with_name("static")
LINK = re.compile(r"\]\((#[^)\s]*)\)")


def test_every_part_has_an_id_and_the_checks_exist():
    g = guide.content()
    assert g["title"] and g["intro"]
    ids = [p["id"] for p in g["parts"]]
    assert len(ids) == len(set(ids)) >= 20
    assert all(p["body"] for p in g["parts"])
    assert {p["check"] for p in g["parts"] if p["check"]} <= set(guide.CHECKS)


def test_whats_new_is_dated_newest_first_and_each_line_points_into_the_guide():
    """The rule in CLAUDE.md: a feature adds a dated What's new line that links to the part explaining it."""
    news = guide.content()["whatsNew"]
    assert news
    assert [n["date"] for n in news] == sorted((n["date"] for n in news), reverse=True)
    for n in news:
        assert "#guide/" in n["body"], f"What's new {n['date']} {n['title']!r} links to no part of the guide"


def _views() -> set[str]:
    src = (STATIC / "app.js").read_text()
    here = re.search(r"const VIEWS = \{([^}]*)\}", src).group(1).replace(" ", "").split(",")
    later = re.search(r"const LATER = \{(.*?)\n\};", src, re.S).group(1)
    return {*here, *re.findall(r"(\w+): \(\) => import\(", later)}


def _settings_pages() -> set[str]:
    return set(re.findall(r'^\s*\["(\w+)", "[^"]+", "\w+"\],', (STATIC / "views/settings.js").read_text(), re.M))


def test_every_link_in_the_guide_opens_a_real_screen():
    text = guide.SOURCE.read_text()
    ids = {p["id"] for p in guide.content()["parts"]}
    views, pages = _views(), _settings_pages()
    assert "guide" in views and {"account", "members", "notifications"} <= pages
    links = LINK.findall(text)
    assert len(links) > 20
    for href in links:
        name, _, arg = href[1:].partition("/")
        if name == "guide":
            assert not arg or arg in ids, f"{href}: no such part"
        elif name == "capture":
            assert not arg
        else:
            assert name in views, f"{href}: no such screen"
            if name == "settings" and arg:
                assert arg in pages, f"{href}: no such settings page"


def test_the_web_app_loads_the_guide_offline():
    sw = (STATIC / "sw.js").read_text()
    assert '"/views/guide.js"' in sw and '"/lib/markdown.js"' in sw


def test_markdown_never_parses_html():
    src = (STATIC / "lib/markdown.js").read_text()
    assert "innerHTML" not in src and "insertAdjacentHTML" not in src


def test_progress_ticks_by_hand_and_by_itself(owner):
    g = owner.get("/api/guide").json()
    assert g["done"] == 0 and not g["started"] and g["next"] == "idea" and g["total"] == len(g["parts"])
    first = next(p for p in g["parts"] if p["id"] == "first-task")
    assert first["check"] == "task" and not first["done"]

    owner.post("/api/tasks", json={"title": "Clean the kitchen", "points": 30})
    first = next(p for p in owner.get("/api/guide").json()["parts"] if p["id"] == "first-task")
    assert first["done"] and first["auto"]

    g = owner.post("/api/guide/progress", json={"part": "idea"}).json()
    assert g["started"] and g["done"] == 2 and g["next"] == "around"
    g = owner.post("/api/guide/progress", json={"part": "idea", "done": False}).json()
    assert g["done"] == 1 and g["next"] == "idea"
    assert owner.post("/api/guide/progress", json={"part": "nope"}).status_code == 404

    owner.post("/api/guide/progress", json={"part": "around"})
    g = owner.post("/api/guide/progress", json={"reset": True}).json()
    assert g["done"] == 1 and not g["started"]  # what Bounty saw you do stays done


def test_whats_new_counts_only_what_came_after_you_last_looked(owner, store, monkeypatch):
    assert owner.get("/api/summary").json()["counts"]["guideNew"] == 0  # never opened: the tour is new, not the list
    g = owner.post("/api/guide/progress", json={"seen": True}).json()
    assert g["unseen"] == 0 and not any(n["new"] for n in g["whatsNew"])

    newer = {**guide.content(), "whatsNew": [{"date": "2999-01-01", "title": "Flying cars", "body": "[x](#guide/idea)"},
                                             *guide.content()["whatsNew"]]}
    monkeypatch.setattr(guide, "content", lambda: newer)
    assert owner.get("/api/summary").json()["counts"]["guideNew"] == 1
    g = owner.get("/api/guide").json()
    assert g["unseen"] == 1 and g["whatsNew"][0]["new"]
    owner.post("/api/guide/progress", json={"seen": True})
    assert owner.get("/api/summary").json()["counts"]["guideNew"] == 0


def test_the_card_on_today_until_put_away(owner):
    card = owner.get("/api/summary").json()["guide"]
    assert card == {"done": 0, "total": card["total"], "next": "idea", "started": False}
    owner.post("/api/guide/progress", json={"hidden": True})
    assert owner.get("/api/summary").json()["guide"] is None
    owner.post("/api/guide/progress", json={"hidden": False})
    assert owner.get("/api/summary").json()["guide"]["next"] == "idea"


def test_progress_is_each_members_own(app, owner):
    sam = member(app, owner, "sam")
    owner.post("/api/guide/progress", json={"part": "idea"})
    owner.post("/api/tasks", json={"title": "Mine", "points": 5})
    g = sam.get("/api/guide").json()
    assert g["done"] == 0 and not g["started"]
    assert TestClient(app).get("/api/guide").status_code == 401


@pytest.fixture
def run(app, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "CONFIG", tmp_path / "cli.json")
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    monkeypatch.delenv("BOUNTY_TOKEN", raising=False)

    def init(self, url, token):
        self.url = url
        self.http = TestClient(app, headers={"Authorization": f"Bearer {token}"} if token else {})
    monkeypatch.setattr(cli.Api, "__init__", init)

    def go(*argv, as_json=True):
        code = cli.main((["--json"] if as_json else []) + list(argv))
        o = capsys.readouterr().out
        return code, (json.loads(o) if as_json and o.strip() else o)
    return go


def test_cli_guide(run):
    assert run("setup", "me")[0] == 0
    code, g = run("guide")
    assert code == 0 and g["next"] == "idea"
    code, text = run("guide", "show", as_json=False)
    assert code == 0 and text.startswith("1. The idea") and "<!--" not in text and "bounty guide show around" in text
    code, p = run("guide", "show", "3")
    assert p["id"] == "first-task"
    assert run("guide", "done", "1")[1]["done"] == 1
    assert run("guide", "done", "idea", "--undo")[1]["done"] == 0
    assert run("guide", "done", "99")[0] != 0
    assert run("guide", "new")[1][0]["date"]
    assert run("guide", "hide")[1]["hidden"] is True
    assert run("guide", "reset")[1]["hidden"] is False
