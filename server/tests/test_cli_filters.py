"""CLI: filter, search, bulk and layout, each with --json."""

import json

import pytest
from fastapi.testclient import TestClient

from bounty import cli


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
        if not as_json:
            return code, o
        return code, json.loads(o) if o.strip() else None
    go("setup", "me")
    return go


def test_cli_filters(run):
    a = run("add", "Report", "-p", "10", "--project", "Work", "--priority", "1")[1]
    run("add", "Dishes", "-p", "5", "--project", "Home")
    code, f = run("filter", "add", "Urgent", "p1", "|", "@Home", "--favorite", "--color", "red")
    assert code == 0 and f["query"] == "p1 | @Home" and f["favorite"]
    assert [x["name"] for x in run("filter", "ls")[1]] == ["Urgent"]
    code, r = run("filter", "run", "Urgent")
    assert code == 0 and r["filter"]["id"] == f["id"] and len(r["groups"][0]["tasks"]) == 2
    code, r = run("filter", "run", "@Work, @Home")
    assert [g["name"] for g in r["groups"]] == ["@Work", "@Home"] and r["groups"][0]["tasks"][0]["id"] == a["id"]
    code, text = run("filter", "run", "@Work, @Home", as_json=False)
    assert "== @Work (1)" in text and "Report" in text
    code, err = run("filter", "run", "p1 &")
    assert code == 2 and "character" in err["error"]
    assert run("filter", "check", "today | od")[1]["ok"]
    assert run("filter", "check", "today |")[0] == 2
    code, f2 = run("filter", "edit", "urgent", "--name", "Hot", "--no-favorite", "--layout", "board")
    assert f2["name"] == "Hot" and not f2["favorite"] and f2["layout"] == "board"
    assert run("layout", "filter", "Hot")[1]["layout"] == "board"
    assert run("layout", "project", "Work", "calendar")[1]["layout"] == "calendar"
    assert run("filter", "rm", "Hot")[1]["ok"]
    assert run("filter", "rm", "Hot")[0] == 1


def test_cli_search_and_bulk(run):
    a = run("add", "Renew passport", "-p", "10")[1]
    b = run("add", "Taxes", "-p", "5", "--notes", "passport photo")[1]
    code, ts = run("search", "passport")
    assert code == 0 and [t["id"] for t in ts] == [a["id"], b["id"]]
    assert "Taxes" in run("search", "photo", "--snippets", as_json=False)[1]
    code, r = run("bulk", "priority", str(a["id"]), str(b["id"]), "--priority", "2")
    assert r["ok"] == 2 and {x["task"]["priority"] for x in r["results"]} == {2}
    code, r = run("bulk", "move", str(a["id"]), "--project", "Admin")
    assert code == 1  # no such project: the CLI says so before sending anything
    run("projects", "add", "Admin")
    code, r = run("bulk", "move", str(a["id"]), "--project", "Admin")
    assert r["results"][0]["task"]["project"] == "Admin"
    code, r = run("bulk", "reschedule", str(a["id"]), "--date", "2027-01-05")
    assert r["results"][0]["task"]["due"].startswith("2027-01-0")
    code, r = run("bulk", "label", str(a["id"]), str(b["id"]), "--label", "paper")
    assert r["ok"] == 2
    code, r = run("bulk", "complete", str(a["id"]), "999", "--idem-key", "x1")
    assert r["ok"] == 1 and r["failed"] == 1
    code, r = run("bulk", "complete", str(a["id"]), "999", "--idem-key", "x1")
    assert r["replayed"] and run("balance")[1]["balance"] == 10
    code, text = run("bulk", "delete", str(b["id"]), as_json=False)
    assert "1 of 1 delete" in text
    assert run("bulk", "reschedule", str(a["id"]))[0] == 1
