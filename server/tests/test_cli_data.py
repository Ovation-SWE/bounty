"""CLI: export, import, templates, backup and calendar, each with --json."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bounty import cli
from bounty.calendar_feed import create_calendar_app

FIXTURE = Path(__file__).parent / "fixtures" / "Home.csv"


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


def test_cli_export(run, tmp_path):
    run("add", "Gym", "-p", "10", "--project", "Health")
    code, doc = run("export")
    assert code == 0 and doc["format"] == "bounty-export" and doc["tasks"][0]["title"] == "Gym"
    code, r = run("export", "--format", "csv")
    assert code == 0 and r["format"] == "csv" and r["content"].startswith("id,title")
    out = tmp_path / "x.csv"
    code, r = run("export", "--format", "csv", "-o", str(out))
    assert code == 0 and r["bytes"] == out.stat().st_size and "Gym" in out.read_text()
    code, text = run("export", "--format", "csv", as_json=False)
    assert code == 0 and text.splitlines()[1].split(",")[1] == "Gym"


def test_cli_import(run, tmp_path):
    code, r = run("import", str(FIXTURE), "--dry-run")
    assert code == 0 and r["dryRun"] and (r["created"], r["inboxed"]) == (1, 9)
    assert run("ls")[1] == []
    code, r = run("import", str(FIXTURE), "-p", "5")
    assert code == 0 and r["created"] == 10 and {t["project"] for t in run("ls")[1]} == {"Home"}
    code, r = run("import", str(FIXTURE), "-p", "5")
    assert r["created"] == 0 and r["skipped"] == 10
    code, text = run("import", str(FIXTURE), "--dry-run", as_json=False)
    assert code == 0 and "Would import" in text and "imported before" in text
    code, err = run("import", str(tmp_path / "missing.csv"))
    assert code == 1 and "Can't read" in err["error"]
    # a Bounty export is detected by its content
    exported = tmp_path / "export.json"
    run("export", "-o", str(exported))
    code, r = run("import", str(exported))
    assert code == 0 and r["format"] == "bounty" and r["created"] == 0  # all already here


def test_cli_templates(run):
    run("add", "Pack", "-p", "5", "--project", "Trip", "--due", "+2h")
    run("add", "Passport", "-p", "3", "--project", "Trip")
    code, t = run("templates", "save", "Trip", "--project", "Trip")
    assert code == 0 and t["count"] == 2
    code, err = run("templates", "save", "Nothing")
    assert code == 1
    assert [x["name"] for x in run("templates", "ls")[1]] == ["Trip"]
    code, r = run("templates", "apply", "Trip", "--project", "Trip 2", "--idem-key", "k")
    assert code == 0 and {x["project"] for x in r["tasks"]} == {"Trip 2"}
    assert run("templates", "apply", "Trip", "--idem-key", "k")[1]["replayed"] is True
    assert "Trip" in cli.fmt_template(t) and "8 pts" in cli.fmt_template(t)
    assert run("templates", "rm", "Trip")[1]["ok"] is True
    assert run("templates", "rm", "Trip")[0] == 2


def test_cli_backup(run):
    code, b = run("backup", "now")
    assert code == 0 and b["name"].startswith("bounty-") and b["size"] > 0
    code, bs = run("backup", "ls")
    assert [x["name"] for x in bs] == [b["name"]]


def test_cli_calendar(run, store):
    run("add", "Dentist", "-p", "5", "--due", "+1d")
    code, f = run("calendar", "add", "--privacy", "busy")
    assert code == 0 and f["token"].startswith("bty_cal_") and f["url"] is None
    cal = TestClient(create_calendar_app(store))
    assert "SUMMARY:Busy" in cal.get(f["path"]).text
    assert run("calendar", "set", str(f["id"]), "--privacy", "full")[1]["privacy"] == "full"
    assert "SUMMARY:Dentist" in cal.get(f["path"]).text
    assert [x["id"] for x in run("calendar", "ls")[1]["feeds"]] == [f["id"]]
    run("settings", "set", "calendarUrl", "https://nas.example.ts.net:8443")
    code, g = run("calendar", "regenerate", str(f["id"]))
    assert g["url"] == f"https://nas.example.ts.net:8443/cal/{g['token']}.ics"
    assert cal.get(f["path"]).status_code == 404
    assert run("calendar", "revoke", str(g["id"]))[1]["revoked"] is True
    assert run("calendar", "ls")[1]["feeds"] == []
    code, text = run("calendar", "add", as_json=False)
    assert "shown only now" in text and "/cal/bty_cal_" in text


def test_cli_help_lists_the_new_commands():
    text = cli.parser().format_help()
    for c in ("export", "import", "templates", "backup", "calendar"):
        assert c in text
    args = cli.parser().parse_args(["serve", "--calendar-port", "8778"])
    assert args.calendar_port == 8778
