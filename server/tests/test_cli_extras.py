"""CLI: comment, attach and activity, each with --json."""

import json

import pytest
from fastapi.testclient import TestClient

from bounty import cli


@pytest.fixture
def run(app, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "CONFIG", tmp_path / "cli.json")
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    monkeypatch.delenv("BOUNTY_TOKEN", raising=False)
    monkeypatch.delenv("BOUNTY_FILES_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    def init(self, url, token):
        self.url = url
        self.http = TestClient(app, headers={"Authorization": f"Bearer {token}"} if token else {})

    monkeypatch.setattr(cli.Api, "__init__", init)

    def go(*argv, as_json=True):
        code = cli.main((["--json"] if as_json else []) + list(argv))
        o = capsys.readouterr().out
        if not as_json:
            return code, o
        return code, json.loads(o) if o.strip() else None
    go("setup", "me")
    return go


def test_cli_comments(run):
    t = run("add", "Gym", "-p", "10")[1]
    code, c = run("comment", "add", str(t["id"]), "legs", "day")
    assert code == 0 and c["body"] == "legs day" and c["author"] == "me"
    assert run("comment", "edit", str(c["id"]), "arms")[1]["body"] == "arms"
    code, cs = run("comment", "list", str(t["id"]))
    assert [x["body"] for x in cs] == ["arms"]
    code, text = run("comment", "ls", str(t["id"]), as_json=False)
    assert code == 0 and "arms" in text
    assert run("comment", "rm", str(c["id"]))[1]["ok"]
    code, err = run("comment", "add", "999", "hi")
    assert code == 2 and "No task" in err["error"]


def test_cli_attachments(run, tmp_path):
    t = run("add", "Taxes", "-p", "10")[1]
    f = tmp_path / "receipt.pdf"
    f.write_bytes(b"%PDF-1.4 " + b"x" * 200000)
    code, a = run("attach", "add", str(t["id"]), str(f))
    assert code == 0 and a["name"] == "receipt.pdf" and a["mime"] == "application/pdf" and a["size"] == f.stat().st_size
    assert [x["id"] for x in run("attach", "list", str(t["id"]))[1]] == [a["id"]]
    code, got = run("attach", "get", str(a["id"]), "-o", str(tmp_path / "out.pdf"))
    assert code == 0 and (tmp_path / "out.pdf").read_bytes() == f.read_bytes() and got["bytes"] == a["size"]
    code, err = run("attach", "get", str(a["id"]), "-o", str(tmp_path / "out.pdf"))
    assert code == 1 and "already exists" in err["error"]
    assert run("attach", "limit")[1]["maxMB"] == 100
    assert run("attach", "limit", "1")[1]["maxMB"] == 1
    code, err = run("attach", "add", str(t["id"]), str(f), "--name", "../../x.pdf")  # 200 KB: fits
    assert code == 0 and err["name"] == "x.pdf"
    assert run("attach", "rm", str(a["id"]))[1]["ok"]
    code, err = run("attach", "get", str(a["id"]))
    assert code == 2 and "No attachment" in err["error"]


def test_cli_activity(run):
    t = run("add", "Bins", "-p", "5")[1]
    run("done", str(t["id"]))
    run("comment", "add", str(t["id"]), "done!")
    code, es = run("activity")
    assert code == 0 and [e["kind"] for e in es] == ["commented", "completed", "created"]
    assert len(run("activity", "--task", str(t["id"]), "--limit", "1")[1]) == 1
    assert run("activity", "--before", str(es[1]["id"]))[1][0]["kind"] == "created"
    code, text = run("activity", as_json=False)
    assert code == 0 and "me checked off #" in text and "me commented on" in text


def test_cli_insights_goals_daysoff(run):
    run("add", "Gym", "-p", "10")
    code, g = run("goals", "set", "--daily", "2", "--weekly", "9", "--notify")
    assert code == 0 and g["settings"] | {"vacations": [], "daysOff": []} == {
        "daily": 2, "weekly": 9, "daysOff": [], "notify": True, "vacations": [], "onVacation": False}
    assert run("goals", "show")[1]["daily"]["goal"] == 2
    code, err = run("goals", "set")
    assert code == 1 and "Say what" in err["error"]
    assert run("daysoff", "set", "sat", "Sun")[1]["daysOff"] == ["sat", "sun"]
    assert run("daysoff", "set", "none")[1]["daysOff"] == []
    code, v = run("daysoff", "vacation", "start", "--from", "2026-01-01", "--until", "2026-01-05", "--note", "ski")
    assert code == 0 and v["note"] == "ski"
    assert run("daysoff", "show")[1]["vacations"][0]["end"] == "2026-01-05"
    assert run("daysoff", "vacation", "end")[1]["ended"] == 0
    assert run("daysoff", "vacation", "rm", str(v["id"]))[1]["vacations"] == []
    code, r = run("insights", "--days", "30")
    assert code == 0 and r["days"] == 30 and len(r["daily"]) == 30
    code, text = run("insights", as_json=False)
    assert code == 0 and "Last 7 days" in text and "Today" in text
    run("projects", "add", "Home")
    code, p = run("insights", "--project", "Home")
    assert code == 0 and p["project"]["name"] == "Home" and len(p["burndown"]) == 28
    code, text = run("insights", "--project", "Home", "--no-subprojects", as_json=False)
    assert code == 0 and "without sub-projects" in text


def test_cli_remind_edit_and_notify_ls(run):
    t = run("add", "Plants", "-p", "5", "--due", "tomorrow 18:00")[1]
    r = run("remind", "add", str(t["id"]), "--before", "30m")[1]
    code, r2 = run("remind", "edit", str(r["id"]), "--before", "2h")
    assert code == 0 and r2["offsetMin"] == 120 and r2["kind"] == "relative"
    code, err = run("remind", "edit", str(r["id"]))
    assert code != 0 and "Nothing to change" in err["error"]
    assert run("notify", "test")[1]["ok"]
    code, ns = run("notify", "ls")
    assert code == 0 and ns[0]["title"] == "Bounty test"
    assert run("notify", "ls", "--since", str(ns[0]["id"]))[1] == []
