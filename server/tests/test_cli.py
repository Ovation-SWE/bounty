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
    for c in ("add", "done", "review", "apps", "offers", "invites", "inbox", "parse", "changes", "streaks", "balance", "serve", "members", "reviewer"):
        assert c in text


def test_cli_offers(run, app):
    run("setup", "me")
    code, inv = run("invites", "add", "Sam")
    assert code == 0 and inv["url"].endswith(inv["path"])
    guest = TestClient(app).post(f"/api/inbox/{inv['token']}", json={"name": "Sam", "title": "Mow", "points": 15})
    assert guest.status_code == 200
    code, pending = run("offers", "ls")
    assert [o["title"] for o in pending] == ["Mow"]
    code, r = run("offers", "accept", str(pending[0]["id"]), "-p", "20")
    assert r["task"]["points"] == 20 and r["task"]["offeredBy"] == "Sam"
    assert run("offers", "ls")[1] == []
    code, err = run("offers", "send", "x", "-p", "5")
    assert code == 2 and "who the offer is for" in err["error"]  # nobody else here yet: they add a task
    assert run("invites", "revoke", str(inv["id"]))[0] == 0


def test_cli_inbox(run):
    run("setup", "me")
    code, i = run("inbox", "add", "call", "the", "dentist")
    assert code == 0 and i["text"] == "call the dentist"
    assert [x["id"] for x in run("inbox", "ls")[1]] == [i["id"]]
    code, err = run("inbox", "file", str(i["id"]))
    assert code == 2 and "point" in err["error"].lower()
    code, r = run("inbox", "file", str(i["id"]), "-p", "10", "--due", "+2h")
    assert r["task"]["points"] == 10 and r["task"]["due"] and r["item"]["status"] == "filed"
    j = run("inbox", "add", "idea")[1]
    assert run("inbox", "rm", str(j["id"]))[1]["status"] == "discarded"
    assert run("inbox", "ls")[1] == []


def test_cli_one_line_capture_and_parse(run):
    run("setup", "me")
    code, r = run("inbox", "add", "gym", "mon", "wed", "fri", "6pm", "40p", "#health")
    assert code == 0 and r["task"]["repeat"] == "weekly:MO,WE,FR" and r["task"]["points"] == 40
    code, r = run("inbox", "add", "--literal", "read", "5p")
    assert r["task"] is None
    code, r = run("parse", "walk", "tomorrow", "9am", "5p")
    assert r["points"] == 5 and r["title"] == "walk" and r["due"]


def test_cli_changes(run, app, store):
    from datetime import timedelta

    from bounty.db import iso, now

    run("setup", "me")
    code, t = run("add", "Gym", "-p", "20", "--penalty", "10", "--due", "+1d")
    assert code == 0
    assert run("edit", str(t["id"]), "--penalty", "0")[1]["change"] is None  # no partner yet
    run("edit", str(t["id"]), "--penalty", "10")
    TestClient(app).post("/api/login", json={"name": "me", "password": "owner-pass"})
    assert run("partner", "add", "pal")[0] == 0
    store.run("UPDATE tasks SET created = ? WHERE id = ?", iso(now() - timedelta(hours=1)), t["id"])
    code, r = run("edit", str(t["id"]), "--penalty", "0")
    assert r["change"]["summary"] == "penalty 10 → 0"
    code, d = run("rm", str(t["id"]))
    assert d["deleted"] is False
    assert [c["kind"] for c in run("changes", "ls")[1]] == ["delete"]  # it replaced the edit request
    assert run("changes", "cancel", str(d["change"]["id"]))[1]["status"] == "cancelled"
    code, err = run("changes", "approve", str(r["change"]["id"]))
    assert code == 4  # only the partner approves


def test_cli_streaks(run):
    run("setup", "me")
    assert run("streaks")[1] == []
    code, t = run("add", "Gym", "-p", "10", "--repeat", "daily", "--due", "+3h")
    run("done", str(t["id"]))
    code, ss = run("streaks")
    assert code == 0 and ss[0]["current"] == 1 and ss[0]["outcomes"] == ["hit"]
    assert "streak 1" in cli.fmt_streak(ss[0]) and "1 of the last 1" in cli.fmt_streak(ss[0])


def test_cli_offline_capture_queues_and_syncs_in_order(run, tmp_path, monkeypatch):
    run("setup", "me")
    real = cli.Api.__call__
    down = {"on": True}

    def call(self, method, path, **kw):
        if down["on"]:
            raise cli.CliError("Couldn't reach Bounty", 3)
        return real(self, method, path, **kw)

    monkeypatch.setattr(cli.Api, "__call__", call)
    code, q = run("inbox", "add", "first", "5p")
    assert code == 0 and q["queued"] is True and q["waiting"] == 1
    assert run("inbox", "add", "second", "5p")[1]["waiting"] == 2
    assert run("inbox", "sync")[1]["waiting"] == 2  # still down: nothing lost

    down["on"] = False
    code, r = run("inbox", "add", "third", "5p")
    assert code == 0 and r["task"]["title"] == "third"
    titles = [t["title"] for t in run("ls")[1]]
    assert sorted(titles) == ["first", "second", "third"]
    assert run("inbox", "sync")[1] == {"sent": [], "dropped": [], "waiting": 0}
    assert not cli.queue_path().exists()


def test_cli_queue_drops_refused_lines_and_keeps_the_rest(run, monkeypatch):
    run("setup", "me")
    cli.save_queue([{"text": "   ", "key": "k1", "at": "2026-12-08T10:00:00+00:00"},
                    {"text": "ok 5p", "key": "k2", "at": "2026-12-08T10:00:00+00:00"}])
    code, r = run("inbox", "sync")
    assert [d["text"] for d in r["dropped"]] == ["   "] and len(r["sent"]) == 1 and r["waiting"] == 0


def test_cli_summary(run):
    run("setup", "me")
    run("add", "Late", "-p", "4", "--due", "2020-01-01T09:00:00Z")
    code, s = run("summary")
    assert code == 0 and s["counts"]["overdue"] == 1 and "wallet" in s


def test_cli_members_reviewers_and_member_flag(run, monkeypatch):
    run("setup", "me")
    monkeypatch.setenv("BOUNTY_PASSWORD", "bob-pass-1")
    code, bob = run("members", "add", "bob")
    assert code == 0 and bob["role"] == "member"
    run("members", "add", "temp")
    assert [m["name"] for m in run("members", "ls")[1]] == ["me", "bob", "temp"]
    assert run("members", "rm", "temp")[1]["ok"] is True
    code, t = run("add", "Gym", "-p", "20")
    run("done", str(t["id"]))

    # bob logs in, and once he's my reviewer reads, reviews and fines through --member
    assert run("login", "bob")[0] == 0
    assert run("reviewer", "show")[1]["reviewer"] is None
    assert run("balance")[1]["balance"] == 0  # his own wallet
    assert run("--member", "me", "ls")[0] == 4  # he doesn't review me yet
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    run("login", "me")
    assert run("reviewer", "set", "bob")[1]["reviewer"]["name"] == "bob"
    code, t2 = run("add", "Taxes", "-p", "5")
    run("done", str(t2["id"]))
    monkeypatch.setenv("BOUNTY_PASSWORD", "bob-pass-1")
    run("login", "bob")
    assert [m["name"] for m in run("reviewer", "show")[1]["reviewees"]] == ["me"]
    assert [x["title"] for x in run("--member", "me", "ls", "--all")[1]] == ["Taxes", "Gym"]
    assert [x["title"] for x in run("review", "ls")[1]] == ["Taxes"]
    assert run("review", "approve", str(t2["id"]))[1]["task"]["status"] == "approved"
    assert run("--member", "me", "adjust", "--", "-5", "late")[1]["balance"] == 20
    assert run("--member", "me", "balance")[1]["balance"] == 20 and run("balance")[1]["balance"] == 0
    code, o = run("offers", "send", "Walk", "-p", "3", "--penalty", "1")  # to the one member he reviews
    assert code == 0 and o["penalty"] == 1
    assert run("--member", "nobody", "ls")[0] == 1
