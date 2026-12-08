import json
from datetime import datetime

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

    def go(*argv):
        code = cli.main(["--json", *argv])
        o = capsys.readouterr().out
        return code, json.loads(o) if o.strip() else None
    return go


def test_cli_flow(run):
    assert run("setup", "me")[0] == 0
    code, t = run("add", "Clean room", "-p", "30", "-t", "home", "--due", "+2h")
    assert code == 0 and t["points"] == 30 and t["tags"] == ["home"] and t["due"]
    code, r = run("done", str(t["id"]))
    assert r["wallet"]["balance"] == 30
    assert run("balance")[1]["balance"] == 30
    assert [e["kind"] for e in run("history")[1]] == ["earn"]
    code, err = run("done", str(t["id"]))
    assert code == 2 and "isn't open" in err["error"]


def test_cli_requires_login(run):
    code, err = run("ls")
    assert code == 4


def test_parse_due():
    assert cli.parse_due("none") == ""
    assert datetime.fromisoformat(cli.parse_due("tomorrow 9:30")).hour == 9
    assert datetime.fromisoformat(cli.parse_due("2026-12-24T18:00")).tzinfo is not None
    assert cli.parse_due("2026-12-24T18:00:00Z").endswith("+00:00")
    with pytest.raises(cli.CliError):
        cli.parse_due("whenever")


def test_every_command_has_help():
    text = cli.parser().format_help()
    for c in ("add", "done", "review", "apps", "balance", "serve"):
        assert c in text
