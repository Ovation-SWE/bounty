"""The optional Claude API features. The HTTP transport is always mocked: these tests never call Anthropic."""

import json
import logging
from datetime import UTC, datetime
from typing import ClassVar

import httpx
import pytest

from bounty import ai

KEY = "sk-ant-test-0123456789-SECRET"
NOW = datetime(2026, 12, 9, 15, 30, tzinfo=UTC)  # a Wednesday


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setattr(ai, "now", lambda: NOW)


@pytest.fixture
def anthropic(monkeypatch):
    """A fake Anthropic. Set `.reply` to the model's JSON answer (or `.response` to a whole httpx.Response)."""

    class Fake:
        calls: ClassVar[list[httpx.Request]] = []
        reply: ClassVar[dict | str] = {"tasks": [], "note": ""}
        response: httpx.Response | None = None
        error: Exception | None = None

        def handler(self, request: httpx.Request):
            self.calls.append(request)
            if self.error:
                raise self.error
            if self.response is not None:
                return self.response
            if request.method == "GET":
                return httpx.Response(200, json={"id": "claude-haiku-5-5", "display_name": "Claude Haiku 5.5"})
            text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
            return httpx.Response(200, json={
                "id": "msg_1", "type": "message", "role": "assistant", "stop_reason": "end_turn",
                "content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": text}]})

    fake = Fake()
    fake.calls = []
    monkeypatch.setattr(ai, "transport", httpx.MockTransport(fake.handler))
    return fake


@pytest.fixture
def keyed(owner):
    assert owner.patch("/api/ai", json={"key": KEY}).status_code == 200
    return owner


def test_off_by_default_and_no_network_without_a_key(owner, anthropic):
    s = owner.get("/api/ai").json()
    assert s["enabled"] is False and s["keySet"] is False and s["model"] == ai.DEFAULT_MODEL
    for path, body in (("/api/ai/assist", {"text": "call mom sunday"}), ("/api/ai/filter", {"text": "overdue"}),
                       ("/api/ai/test", {})):
        r = owner.post(path, json=body)
        assert r.status_code == 409 and "Settings" in r.json()["detail"]
    assert anthropic.calls == []


def test_preview_needs_no_key_and_sends_nothing(owner, anthropic):
    r = owner.post("/api/ai/assist", json={"text": "call mom sunday", "preview": True}).json()
    assert r["preview"] is True and r["request"]["url"] == "https://api.anthropic.com/v1/messages"
    assert "call mom sunday" in r["request"]["body"]["messages"][0]["content"]
    assert anthropic.calls == []


def test_set_model_and_key_is_never_returned(keyed, partner, client, anthropic, store):
    s = keyed.patch("/api/ai", json={"model": "claude-opus-5-5"}).json()
    assert s["enabled"] and s["keySet"] and s["model"] == "claude-opus-5-5"
    assert store.setting("aiKey") == KEY
    for c in (keyed, partner):
        for path in ("/api/ai", "/api/me", "/api/summary", "/api/users", "/api/notifications"):
            assert KEY not in c.get(path).text
    assert KEY not in keyed.get("/api/settings").text
    assert KEY not in keyed.post("/api/ai/test", json={"preview": True}).text
    assert KEY not in keyed.post("/api/ai/assist", json={"text": "x", "preview": True}).text
    assert set(ai.SECRET_SETTINGS) == {"aiKey"}
    assert keyed.patch("/api/ai", json={"model": "gpt-4"}).status_code == 400
    assert keyed.patch("/api/ai", json={"key": "has space"}).status_code == 400
    assert keyed.patch("/api/ai", json={"aiKey": "x"}).status_code == 400
    assert keyed.patch("/api/settings", json={"aiKey": "x"}).status_code == 400
    assert keyed.patch("/api/ai", json={"key": ""}).json()["enabled"] is False


def test_only_the_admin_sets_the_key(owner, partner, anthropic, store):
    """The key is the server's; the admin sets it, and any member then uses AI on their own lists."""
    r = partner.patch("/api/ai", json={"key": KEY})
    assert r.status_code == 403 and store.setting("aiKey") is None
    s = partner.get("/api/ai").json()
    assert s["canConfigure"] is False and s["canUse"] is True
    owner.patch("/api/ai", json={"key": KEY})
    assert partner.post("/api/ai/test", json={}).status_code == 403
    assert anthropic.calls == []


def test_ai_context_is_the_members_own(owner, partner, anthropic):
    owner.post("/api/tasks", json={"title": "x", "points": 1, "project": "SecretProject"})
    partner.post("/api/tasks", json={"title": "y", "points": 1, "project": "PalStuff"})
    owner.patch("/api/ai", json={"key": KEY})
    body = partner.post("/api/ai/assist", json={"text": "walk", "preview": True}).json()["request"]["body"]
    text = body["messages"][0]["content"]
    assert "PalStuff" in text and "SecretProject" not in text


def test_assist_sees_the_calendar_and_points_scale(owner, partner, anthropic):
    owner.post("/api/tasks", json={"title": "Owner secret chore", "points": 99})
    partner.post("/api/tasks", json={"title": "Wash the car", "points": 12.5, "effort": 45})
    partner.post("/api/tasks", json={"title": "Do the taxes", "points": 60, "due": "2030-01-01T00:00:00Z"})
    assert partner.patch("/api/goals", json={"daysOff": ["sun"]}).status_code == 200
    owner.patch("/api/ai", json={"key": KEY})
    text = partner.post("/api/ai/assist", json={"text": "walk", "preview": True}).json()["request"]["body"][
        "messages"][0]["content"]
    assert "- Wash the car: 12.5p, ~45m" in text and "- Do the taxes: 60p" in text
    assert "Owner secret chore" not in text and "99p" not in text
    assert "lowest 12.5" in text and "highest 60" in text
    assert "(today)" in text and "(tomorrow)" in text and "Sun" in text and "DAY OFF" in text
    assert text.count(" due, ") == ai.CALENDAR_DAYS


def test_assist_lines_carry_planned_dates_and_points(keyed, anthropic):
    anthropic.reply = {"tasks": [{"line": "File taxes 2030-04-15 plan:2030-04-10@2pm 60p ~2h"}], "note": ""}
    p = keyed.post("/api/ai/assist", json={"text": "taxes"}).json()["proposals"][0]
    assert p["becomes"] == "task" and p["parsed"]["title"] == "File taxes" and p["parsed"]["effort"] == 120
    assert p["parsed"]["scheduledAt"] and p["parsed"]["due"] and p["parsed"]["scheduledAt"] < p["parsed"]["due"]
    t = keyed.post("/api/capture", json={"text": p["line"]}).json()["task"]
    assert t["scheduledAt"] == p["parsed"]["scheduledAt"] and t["points"] == 60


def test_preview_body_equals_the_body_sent(keyed, anthropic):
    keyed.post("/api/tasks", json={"title": "Report", "points": 5, "project": "Work", "tags": ["errand"]})
    for model in ("claude-haiku-5-5", "claude-opus-5-5"):
        keyed.patch("/api/ai", json={"model": model})
        for path, text in (("/api/ai/assist", "gym three times a week"), ("/api/ai/filter", "overdue work tasks")):
            anthropic.reply = {"tasks": [], "note": ""} if "assist" in path else \
                {"status": "open", "project": None, "tag": None, "q": None, "dueBefore": None, "dueAfter": None,
                 "explanation": "x"}
            pv = keyed.post(path, json={"text": text, "preview": True}).json()["request"]
            assert keyed.post(path, json={"text": text}).status_code == 200
            sent = anthropic.calls[-1]
            assert json.loads(sent.content) == pv["body"]
            assert str(sent.url) == pv["url"] and sent.method == pv["method"]
            assert sent.headers["x-api-key"] == KEY and "x-api-key" not in pv["headers"]
            assert {k: v for k, v in sent.headers.items() if k in pv["headers"]} == pv["headers"]
    body = pv["body"]
    assert body["model"] == "claude-opus-5-5" and body["fallbacks"] == "default"
    assert sent.headers["anthropic-beta"] == ai.FALLBACK_BETA
    assert body["output_config"]["format"]["type"] == "json_schema"
    content = body["messages"][0]["content"]
    assert "Work" in content and "errand" in content and "2026-12-09" in content and "Report" not in content


def test_assist_proposals_are_read_by_quick(keyed, anthropic, store):
    store.set_user_setting(1, "timezone", "America/Denver")
    anthropic.reply = {"tasks": [{"line": "Renew passport 2027-02-28"}, {"line": "Call mom sun"},
                                 {"line": "Gym mon wed fri 6pm #health 40p"}, {"line": "   "}, {"line": "sun"}],
                       "note": "Ignored the weather."}
    r = keyed.post("/api/ai/assist", json={"text": "renew passport before March, call mom sunday, gym 3x a week"})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["note"] == "Ignored the weather." and got["skipped"] == ["sun"]
    lines = [p["line"] for p in got["proposals"]]
    assert lines == ["Renew passport 2027-02-28", "Call mom sun", "Gym mon wed fri 6pm #health 40p"]
    passport, mom, gym = (p["parsed"] for p in got["proposals"])
    assert passport["title"] == "Renew passport" and passport["due"].startswith("2027-03-01T06:59")
    assert mom["title"] == "Call mom" and mom["repeat"] is None and mom["due"]
    assert gym["repeat"] == "weekly:MO,WE,FR" and gym["points"] == 40 and gym["tags"] == ["health"]
    assert [p["becomes"] for p in got["proposals"]] == ["inbox", "inbox", "task"]
    # nothing was created: accepting goes through POST /api/capture
    assert keyed.get("/api/tasks").json() == [] and keyed.get("/api/capture").json() == []
    for p in got["proposals"]:
        keyed.post("/api/capture", json={"text": p["line"]})
    assert [t["title"] for t in keyed.get("/api/tasks").json()] == ["Gym"]
    assert [i["text"] for i in keyed.get("/api/capture").json()] == lines[:2]


@pytest.mark.parametrize("reply", [
    "not json at all", "[1, 2]", {"tasks": "Call mom"}, {"tasks": [{"title": "x"}], "note": ""},
    {"tasks": [{"line": 5}], "note": ""}, {"tasks": [{"line": "x"}] * (ai.MAX_PROPOSALS + 1), "note": ""}, {"tasks": [], "note": 3},
])
def test_malformed_assist_answers_are_refused(keyed, anthropic, reply):
    anthropic.reply = reply
    r = keyed.post("/api/ai/assist", json={"text": "stuff"})
    assert r.status_code == 502 and "nothing was used" in r.json()["detail"]
    assert keyed.get("/api/tasks").json() == [] and keyed.get("/api/capture").json() == []


def test_assist_takes_a_long_rant(keyed, anthropic):
    rant = "ugh so much to do, " * 2000 + "call the dentist tomorrow"  # ~40k characters, sent whole
    anthropic.reply = {"tasks": [{"line": f"Task {i}"} for i in range(60)], "note": ""}
    r = keyed.post("/api/ai/assist", json={"text": rant})
    assert r.status_code == 200, r.text
    assert len(r.json()["proposals"]) == 60
    sent = json.loads(anthropic.calls[-1].content)
    assert rant in sent["messages"][0]["content"] and sent["max_tokens"] == ai.ASSIST_MAX_TOKENS


def test_text_past_the_context_window_is_explained(keyed, anthropic):
    anthropic.response = httpx.Response(400, json={"type": "error", "error": {
        "type": "invalid_request_error", "message": "prompt is too long: 300000 tokens > 200000 maximum"}})
    r = keyed.post("/api/ai/assist", json={"text": "x"})
    assert r.status_code == 413 and "Split it" in r.json()["detail"]


def test_refusal_and_truncation(keyed, anthropic):
    anthropic.response = httpx.Response(200, json={"stop_reason": "refusal", "content": []})
    assert keyed.post("/api/ai/assist", json={"text": "x"}).status_code == 422
    anthropic.response = httpx.Response(200, json={"stop_reason": "max_tokens", "content": [{"type": "text", "text": "{"}]})
    assert "cut off" in keyed.post("/api/ai/assist", json={"text": "x"}).json()["detail"]


@pytest.mark.parametrize("status,ours,words", [
    (401, 400, "refused the API key"), (404, 400, "isn't available"), (429, 429, "rate-limiting"),
    (529, 503, "busy"), (400, 502, "bad field"),
])
def test_api_errors_are_clear(keyed, anthropic, status, ours, words):
    anthropic.response = httpx.Response(status, json={"type": "error", "error": {"type": "x", "message": "bad field"}})
    r = keyed.post("/api/ai/filter", json={"text": "overdue"})
    assert r.status_code == ours and words in r.json()["detail"]


def test_offline_and_timeout(keyed, anthropic):
    anthropic.error = httpx.ConnectError("no route")
    assert keyed.post("/api/ai/test", json={}).status_code == 503
    anthropic.error = httpx.ReadTimeout("slow")
    assert keyed.post("/api/ai/assist", json={"text": "x"}).status_code == 504


def test_test_key_makes_one_free_call(keyed, anthropic):
    r = keyed.post("/api/ai/test", json={}).json()
    assert r["ok"] and r["name"] == "Claude Haiku 5.5"
    (req,) = anthropic.calls
    assert req.method == "GET" and req.url.path == "/v1/models/claude-haiku-5-5" and not req.content


def test_filter_returns_params_and_tasks(keyed, anthropic):
    a = keyed.post("/api/tasks", json={"title": "Report", "points": 5, "project": "Work", "due": "2026-12-08T10:00:00Z"}).json()
    keyed.post("/api/tasks", json={"title": "Slides", "points": 5, "project": "Work", "due": "2026-12-20T10:00:00Z"})
    keyed.post("/api/tasks", json={"title": "Dishes", "points": 5, "project": "Home", "due": "2026-12-01T10:00:00Z"})
    anthropic.reply = {"status": "open", "project": "Work", "tag": None, "q": None,
                       "dueBefore": "2026-12-09T15:30:00Z", "dueAfter": None, "explanation": "Overdue work tasks"}
    r = keyed.post("/api/ai/filter", json={"text": "overdue work tasks"}).json()
    assert r["params"] == {"status": "open", "project": "Work", "dueBefore": "2026-12-09T15:30:00+00:00"}
    assert r["explanation"] == "Overdue work tasks" and [t["id"] for t in r["tasks"]] == [a["id"]]
    anthropic.reply = {**anthropic.reply, "status": "sideways"}
    assert keyed.post("/api/ai/filter", json={"text": "x"}).status_code == 502
    anthropic.reply = {**anthropic.reply, "status": None, "dueBefore": "next tuesday"}
    assert keyed.post("/api/ai/filter", json={"text": "x"}).status_code == 502


def test_the_key_is_never_logged(keyed, anthropic, caplog):
    caplog.set_level(logging.DEBUG)
    keyed.post("/api/ai/test", json={})
    anthropic.response = httpx.Response(401, json={"error": {"message": "invalid x-api-key"}})
    keyed.post("/api/ai/assist", json={"text": "x"})
    assert KEY not in caplog.text


# --- CLI -------------------------------------------------------------------------------------------------

@pytest.fixture
def run(app, tmp_path, monkeypatch, capsys):
    import io

    from fastapi.testclient import TestClient

    from bounty import cli

    monkeypatch.setattr(cli, "CONFIG", tmp_path / "cli.json")
    monkeypatch.setenv("BOUNTY_PASSWORD", "owner-pass")
    monkeypatch.delenv("BOUNTY_TOKEN", raising=False)

    def init(self, url, token):
        self.url = url
        self.http = TestClient(app, headers={"Authorization": f"Bearer {token}"} if token else {})

    monkeypatch.setattr(cli.Api, "__init__", init)

    def go(*argv, stdin=""):
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        code = cli.main(["--json", *argv])
        o = capsys.readouterr().out
        return code, json.loads(o) if o.strip() else None
    return go


def test_cli_ai(run, anthropic, store):
    assert run("setup", "me")[0] == 0
    code, s = run("ai", "status")
    assert code == 0 and s["enabled"] is False
    code, err = run("ai", "assist", "call mom sunday")
    assert code == 2 and "AI is off" in err["error"]
    code, s = run("ai", "key", "set", "--model", "claude-opus-5-5", stdin=KEY + "\n")
    assert code == 0 and s["enabled"] and s["model"] == "claude-opus-5-5" and KEY not in json.dumps(s)
    assert store.setting("aiKey") == KEY
    assert run("ai", "model", "claude-haiku-5-5")[1]["model"] == "claude-haiku-5-5"
    assert run("ai", "test")[1]["ok"] is True

    code, pv = run("ai", "assist", "call mom sunday", "--preview")
    assert code == 0 and pv["preview"] and len(anthropic.calls) == 1  # only the key test so far
    anthropic.reply = {"tasks": [{"line": "Call mom sun"}, {"line": "Gym mon wed fri 40p"}], "note": ""}
    code, r = run("ai", "assist", "call mom sunday")
    assert code == 0 and [p["line"] for p in r["proposals"]] == ["Call mom sun", "Gym mon wed fri 40p"]
    assert json.loads(anthropic.calls[-1].content) == pv["request"]["body"]
    assert store.one("SELECT COUNT(*) n FROM tasks")["n"] == 0
    code, r = run("ai", "assist", "call mom sunday", "--add")
    assert code == 0 and [bool(i["task"]) for i in r["added"]] == [False, True]
    assert store.one("SELECT COUNT(*) n FROM tasks")["n"] == 1 and store.one("SELECT COUNT(*) n FROM inbox")["n"] == 2

    anthropic.reply = {"status": "active", "project": None, "tag": None, "q": "gym", "dueBefore": None,
                       "dueAfter": None, "explanation": "Gym tasks"}
    code, r = run("ai", "filter", "gym stuff")
    assert code == 0 and r["params"] == {"status": "active", "q": "gym"} and [t["title"] for t in r["tasks"]] == ["Gym"]
    assert run("ai", "filter", "gym stuff", "--preview")[1]["request"]["body"]["model"] == "claude-haiku-5-5"

    code, s = run("ai", "key", "clear")
    assert code == 0 and s["enabled"] is False and store.setting("aiKey") is None


def test_cli_ai_help():
    from bounty import cli

    assert "ai" in cli.parser().format_help()


def test_members_have_a_daily_limit_and_the_admin_sets_it(app, keyed, anthropic):
    from conftest import member
    bob = member(app, keyed, "bob")
    assert bob.patch("/api/ai", json={"dailyLimit": 5}).status_code == 403
    s = keyed.patch("/api/ai", json={"dailyLimit": 2}).json()
    assert s["dailyLimit"] == 2 and s["limited"] is False  # the admin isn't limited
    assert bob.get("/api/ai").json()["limited"] is True
    for _ in range(2):
        assert bob.post("/api/ai/assist", json={"text": "call mom"}).status_code == 200
    assert bob.post("/api/ai/assist", json={"text": "call mom", "preview": True}).status_code == 200  # previews are free
    r = bob.post("/api/ai/assist", json={"text": "call mom"})
    assert r.status_code == 429 and "2 AI requests" in r.json()["detail"]
    assert len(anthropic.calls) == 2 and bob.get("/api/ai").json()["usedToday"] == 2
    for _ in range(3):
        assert keyed.post("/api/ai/assist", json={"text": "call mom"}).status_code == 200
    assert keyed.patch("/api/ai", json={"dailyLimit": 0}).status_code == 400
    assert keyed.patch("/api/ai", json={"dailyLimit": None}).json()["dailyLimit"] is None
    assert bob.post("/api/ai/assist", json={"text": "call mom"}).status_code == 200


def test_the_default_daily_limit(owner):
    assert owner.get("/api/ai").json()["dailyLimit"] == ai.DEFAULT_DAILY_LIMIT
