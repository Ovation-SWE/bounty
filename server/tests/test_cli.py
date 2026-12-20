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
    for c in ("add", "done", "apps", "offers", "invites", "inbox", "parse", "streaks", "balance", "serve", "members",
              "partner", "failures", "contacts"):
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
    code, err = run("offers", "send", "x", "-p", "5", "--to", "nobody")
    assert code == 2 and "No member called nobody" in err["error"]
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


def test_cli_edits_apply_at_once(run, app, store):
    run("setup", "me")
    code, t = run("add", "Gym", "-p", "20", "--penalty", "10", "--due", "+1d")
    assert code == 0
    assert run("partner", "add", "pal")[0] == 0
    assert run("edit", str(t["id"]), "--penalty", "0")[1]["penalty"] == 0  # a partner has no say
    assert run("rm", str(t["id"]))[1]["deleted"] is True
    with pytest.raises(SystemExit):
        run("changes", "ls")  # gone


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


def test_cli_members_partners_and_contacts(run, monkeypatch, store):
    run("setup", "me")
    monkeypatch.setenv("BOUNTY_PASSWORD", "bob-pass-1")
    code, bob = run("members", "add", "bob")
    assert code == 0 and bob["role"] == "member"
    run("members", "add", "temp")
    assert [m["name"] for m in run("members", "ls")[1]] == ["me", "bob", "temp"]
    assert run("members", "rm", "temp")[1]["ok"] is True
    with pytest.raises(SystemExit):
        run("--member", "me", "ls")  # no such flag any more

    # I choose bob as my partner and miss a task; bob hears about it, and sees nothing else of mine
    assert run("partner", "show")[1]["partner"] is None
    assert run("partner", "set", "bob")[1]["partnerPending"]["name"] == "bob"
    run("login", "bob")
    assert [r["name"] for r in run("partner", "show")[1]["partnerRequests"]] == ["me"]
    assert run("partner", "accept", "me")[1]["partnerOf"][0]["name"] == "me"
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    run("login", "me")
    assert run("partner", "show")[1]["partner"]["name"] == "bob"
    monkeypatch.setenv("BOUNTY_PASSWORD", "bob-pass-1")
    code, t = run("add", "Gym", "-p", "20", "--due", "2020-01-01T09:00:00Z")
    run("add", "Diary", "-p", "5", "--due", "2020-01-01T09:00:00Z", "-t", "private")
    from bounty import scheduler
    scheduler.tick(store)
    assert {f["title"] for f in run("failures")[1]} == {"Gym", "Diary"}
    run("login", "bob")
    assert [m["name"] for m in run("partner", "show")[1]["partnerOf"]] == ["me"]
    feed = run("partner", "failures")[1]
    assert [f["title"] for f in feed["members"][0]["failures"]] == ["Gym"] and feed["new"] == 1
    assert run("partner", "failures")[1]["new"] == 0  # marked seen
    assert run("balance")[1]["balance"] == 0  # his own wallet

    # bob can offer me tasks (he's my partner); I can't offer him any until he adds me
    code, o = run("offers", "send", "Walk", "-p", "3", "--penalty", "1", "--to", "me")
    assert code == 0 and o["penalty"] == 1
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    run("login", "me")
    assert run("offers", "send", "Dishes", "-p", "3", "--to", "bob")[0] == 4
    assert run("offers", "accept", str(o["id"]), "--penalty", "0")[1]["task"]["penalty"] == 0
    monkeypatch.setenv("BOUNTY_PASSWORD", "bob-pass-1")
    run("login", "bob")
    assert [c["name"] for c in run("contacts", "add", "me")[1]] == ["me"]
    assert [c["name"] for c in run("contacts", "ls")[1]] == ["me"]
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    run("login", "me")
    assert run("offers", "send", "Dishes", "-p", "3", "--to", "bob")[0] == 0
    assert run("partner", "clear")[1]["partner"] is None



def test_cli_working_together(run, monkeypatch):
    """share, board, offers send --shared, start --together, focus, templates share, postponed."""
    run("setup", "me")
    monkeypatch.setenv("BOUNTY_PASSWORD", "sam-pass-1")
    run("members", "add", "sam")
    run("projects", "add", "House")
    people = run("share", "add", "House", "sam")[1]
    assert [p["name"] for p in people] == ["me", "sam"]
    assert [p["name"] for p in run("share", "ls")[1]] == ["House"]
    code, post = run("board", "post", "Bins", "-p", "5", "--project", "House")
    assert code == 0 and post["project"] == "House"
    code, o = run("offers", "send", "Fix tap", "-p", "9", "--to", "sam", "--shared", "House")
    assert code == 0 and o["projectId"] == post["projectId"]
    run("add", "Strip beds", "-p", "2", "--project", "Reset")
    run("templates", "save", "Reset", "--project", "Reset")
    code, t = run("add", "Report", "-p", "3", "--due", "+2h")
    code, s = run("start", str(t["id"]), "--minutes", "25", "--invite", "sam")
    assert code == 0 and s["together"]
    for h in ("+3h", "+4h", "+5h"):
        run("edit", str(t["id"]), "--due", h)
    assert [(p["title"], p["count"]) for p in run("postponed")[1]] == [("Report", 3)]

    run("login", "sam")
    assert run("templates", "share", "Reset", "--to", "me")[0] != 0  # sam has no templates
    view = run("share", "show", "House")[1]
    assert [p["title"] for p in view["posts"]] == ["Bins"] and [x["title"] for x in view["offers"]] == ["Fix tap"]
    assert [p["title"] for p in run("board", "ls")[1]["open"]] == ["Bins"]
    code, got = run("board", "claim", str(post["id"]))
    assert code == 0 and got["task"]["projectId"] == post["projectId"]
    groups = run("focus", "ls")[1]["groups"]
    assert len(groups) == 1
    code, j = run("focus", "join", str(groups[0]["id"]), str(got["task"]["id"]))
    assert code == 0 and [p["name"] for p in j["with"]] == ["me"]
    left = run("share", "rm", "House")[1]
    assert [p["name"] for p in left] == ["me"]

    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    run("login", "me")
    assert run("templates", "share", "Reset", "--to", "sam")[0] != 0  # sam hasn't added me, and left the project


def test_cli_accounts(run, monkeypatch, app):
    run("setup", "me")
    monkeypatch.setenv("BOUNTY_PASSWORD", "bob-pass-1")
    run("members", "add", "bob")
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    code, link = run("password", "link", "bob")
    assert code == 0 and link["token"].startswith("bty_reset_")
    monkeypatch.setenv("BOUNTY_NEW_PASSWORD", "bob-new-pass")
    code, me = run("password", "reset", f"http://x/#reset={link['token']}")
    assert code == 0 and me["name"] == "bob"
    assert run("account", "rename", "Robert")[1]["user"]["name"] == "Robert"
    assert len(run("sessions", "ls")[1]) == 1
    monkeypatch.setenv("BOUNTY_PASSWORD", "bob-new-pass")
    monkeypatch.setenv("BOUNTY_NEW_PASSWORD", "bob-newer-pass")
    assert run("password", "change")[0] == 0
    assert run("sessions", "end-others")[1] == {"ended": 0}
    assert [b["name"] for b in run("blocks", "add", "me")[1]] == ["me"]
    assert run("blocks", "rm", "me")[1] == []
    assert run("backup", "mine")[1] == []
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    run("login", "me")
    assert run("members", "close", "Robert")[1]["disabled"]
    assert run("members", "reopen", "Robert")[1]["disabled"] is None
    assert run("ai", "limit", "7")[1]["dailyLimit"] == 7
    assert run("ai", "limit", "none")[1]["dailyLimit"] is None
    assert run("settings", "set", "memberList", "connected")[1]["memberList"] == "connected"
    assert run("members", "hand-over", "Robert")[1]["role"] == "admin"


def test_cli_give_and_multi_claim_posts(run, app):
    assert run("setup", "me")[0] == 0
    _, t = run("add", "Fix bike", "-p", "20")
    code, r = run("give", str(t["id"]), "anyone")
    assert code == 0 and r["post"]["sourceTaskId"] == t["id"] and r["task"]["given"]["kind"] == "post"
    code, p = run("board", "post", "Wash a car", "-p", "10", "--slots", "5", "--per-person", "0")
    assert code == 0 and (p["slots"], p["perPerson"]) == (5, 0)
    code, err = run("give", str(t["id"]), "anyone")
    assert code != 0 and "already" in err["error"]
