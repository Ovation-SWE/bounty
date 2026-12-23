"""CLI parity: every route the web app (or a member) can call under /api has a `bounty` command.

A new route fails this test until it's mapped to the command that reaches it, or listed in NOT_CLI with the reason.
--json is a global flag, so every command has it.
"""

import argparse

from bounty.app import create_app
from bounty.cli import parser

# path -> the command ("cmd" or "cmd sub") that calls it; one command may cover several methods
CLI = {
    "/api/activity": "activity", "/api/tasks/{task_id}/activity": "activity",
    "/api/ai": "ai status", "/api/ai/assist": "ai assist", "/api/ai/filter": "ai filter", "/api/ai/test": "ai test",
    "/api/apps": "apps ls", "/api/apps/approve": "apps approve", "/api/apps/{app_id}": "apps revoke",
    "/api/attachments/limits": "attach limit", "/api/attachments/{att_id}": "attach get",
    "/api/attachments/{att_id}/info": "attach list", "/api/tasks/{task_id}/attachments": "attach add",
    "/api/backup": "backup now", "/api/backups": "backup ls",
    "/api/calendar/feeds": "calendar add", "/api/calendar/feeds/{feed_id}": "calendar set",
    "/api/calendar/feeds/{feed_id}/regenerate": "calendar regenerate",
    "/api/capture": "inbox add", "/api/capture/{item_id}": "inbox rm", "/api/capture/{item_id}/file": "inbox file",
    "/api/comments/{comment_id}": "comment edit", "/api/tasks/{task_id}/comments": "comment add",
    "/api/export": "export", "/api/import": "import",
    "/api/sync": "sync",
    "/api/filter": "filter run", "/api/filter/check": "filter check", "/api/filters": "filter add",
    "/api/filters/{filter_id}": "filter edit", "/api/filters/{filter_id}/run": "filter run", "/api/search": "search",
    "/api/goals": "goals set", "/api/goals/vacations": "daysoff vacation",
    "/api/goals/vacations/end": "daysoff vacation", "/api/goals/vacations/{vacation_id}": "daysoff vacation",
    "/api/insights": "insights", "/api/insights/projects/{project_id}": "insights",
    "/api/invites": "invites add", "/api/invites/{invite_id}": "invites revoke",
    "/api/labels": "labels add", "/api/labels/{label_id}": "labels edit",
    "/api/ledger": "history", "/api/ledger/adjust": "adjust", "/api/wallet": "balance",
    "/api/login": "login", "/api/logout": "logout", "/api/setup": "setup", "/api/me": "account rename",
    "/api/signup": "signup", "/api/join-links": "join add", "/api/join-links/{link_id}": "join revoke",
    "/api/members": "members ls", "/api/members/{user_id}": "members rm",
    "/api/users": "members ls", "/api/users/{user_id}": "members rm",  # older names for /api/members
    "/api/notifications": "notify ls", "/api/notifications/test": "notify test",
    "/api/offers": "offers send", "/api/offers/{offer_id}/accept": "offers accept",
    "/api/offers/{offer_id}/decline": "offers decline", "/api/offers/{offer_id}/withdraw": "offers withdraw",
    "/api/parse": "parse",
    "/api/projects": "projects add", "/api/projects/{project_id}": "projects edit", "/api/structure": "projects ls",
    "/api/facets": "projects ls",
    "/api/reminders": "remind list", "/api/reminders/{reminder_id}": "remind edit",
    "/api/reminders/{reminder_id}/snooze": "remind snooze", "/api/tasks/{task_id}/reminders": "remind add",
    "/api/partner": "partner set", "/api/partner/failures": "partner failures",
    "/api/partner/failures/seen": "partner failures", "/api/failures": "failures",
    "/api/contacts": "contacts add", "/api/contacts/{member}": "contacts rm",
    "/api/postponed": "postponed", "/api/templates/{ref}/share": "templates share",
    "/api/projects/{project_id}/shared": "share show", "/api/projects/{project_id}/members": "share add",
    "/api/projects/{project_id}/members/{member}": "share rm",
    "/api/board": "board post", "/api/board/{post_id}/claim": "board claim",
    "/api/board/{post_id}/withdraw": "board withdraw", "/api/tasks/{task_id}/give": "give",
    "/api/focus": "focus ls", "/api/focus/{group_id}/join": "focus join",
    "/api/sections": "sections add", "/api/sections/{section_id}": "sections edit",
    "/api/settings": "settings set", "/api/streaks": "streaks", "/api/summary": "summary",
    "/api/tasks": "add", "/api/tasks/bulk": "bulk", "/api/tasks/{task_id}": "edit",
    "/api/tasks/{task_id}/done": "done", "/api/tasks/{task_id}/undo": "undo", "/api/tasks/{task_id}/move": "move",
    "/api/templates": "templates save", "/api/templates/{ref}": "templates rm",
    "/api/templates/{ref}/apply": "templates apply",
    "/api/allowance": "allowance show", "/api/allowance/usage": "allowance usage", "/api/pause": "pause",
    "/api/tasks/{task_id}/bundles": "bundle add", "/api/bundles/{bundle_id}": "bundle rm",
    "/api/allowance/settings": "recovery set", "/api/allowance/presets": "recovery preset", "/api/tasks/{task_id}/replan": "replan",
    "/api/comeback": "comeback show", "/api/comeback/fresh-start": "comeback fresh-start",
    "/api/week/plan": "week plan",
    "/api/tasks/{task_id}/start": "start", "/api/work/{session_id}/stop": "stop", "/api/work/current": "work",
    "/api/work": "work", "/api/ai/first-step": "ai first-step",
    "/api/avoidance": "avoidance ls", "/api/avoidance/{task_id}/dismiss": "avoidance hide",
    "/api/tasks/{task_id}/stuck": "stuck on", "/api/stuck": "stuck ls", "/api/stuck/{stuck_id}/resolve": "stuck resolve",
    "/api/password": "password change", "/api/password/reset-links": "password link",
    "/api/password/reset": "password reset", "/api/password/reset/{token}": "password reset",
    "/api/sessions": "sessions ls", "/api/sessions/{session_id}": "sessions end",
    "/api/sessions/end-others": "sessions end-others",
    "/api/account/close": "account close", "/api/account": "account delete",
    "/api/members/{user_id}/close": "members close", "/api/members/{user_id}/reopen": "members reopen",
    "/api/admin/hand-over": "members hand-over",
    "/api/partner/requests/{member}/accept": "partner accept", "/api/partner/requests/{member}/decline": "partner decline",
    "/api/partner/of/{member}": "partner leave",
    "/api/blocks": "blocks add", "/api/blocks/{member}": "blocks rm",
    "/api/guide": "guide ls", "/api/guide/progress": "guide done",
    "/api/backups/mine": "backup mine", "/api/backups/{name}/export": "backup restore",
}

NOT_CLI = {
    "/api/events": "a stream that only says when to sync again; scripts run `bounty sync --since` when they want",
    "/api/hello": "the server's name and version, read by clients before they log in",
    "/api/signup/{token}": "the sign-up page checks a join link before you have an account; `bounty signup --join` "
                           "just uses it",
    "/api/inbox/{token}": "the invite-link page, reached with a bty_inv_ token, not a member's login",
    "/api/push/key": "web push: a browser's subscription, meaningless outside one",
    "/api/push/subscribe": "web push",
    "/api/push/unsubscribe": "web push",
    "/api/reminders/{reminder_id}/fired": "only the Android app knows when a place reminder fires",
    "/api/active": "the web app says it was opened; every CLI write already counts as being active",
    "/api/device/accounts": "several accounts on one browser or app (cookies); the CLI has one login per config "
                            "(another account: BOUNTY_TOKEN, or another XDG_CONFIG_HOME)",
    "/api/device/switch": "several accounts on one browser or app, as above",
}


def _paths(tmp_path) -> set[str]:
    app = create_app(tmp_path / "b.db", run_scheduler=False)
    return {p for p in app.openapi()["paths"] if p.startswith("/api/") and not p.startswith("/api/v1")}


def _commands() -> dict[str, set[str]]:
    def subs(p):
        return next((a.choices for a in p._actions if isinstance(a, argparse._SubParsersAction)), {})
    return {name: set(subs(sp)) for name, sp in subs(parser()).items()}


def test_every_api_route_has_a_command(tmp_path):
    paths = _paths(tmp_path)
    missing = sorted(paths - CLI.keys() - NOT_CLI.keys())
    assert not missing, f"no `bounty` command for {missing}: add one, then map it in CLI (or NOT_CLI with why)"
    stale = sorted((CLI.keys() | NOT_CLI.keys()) - paths)
    assert not stale, f"mapped routes that no longer exist: {stale}"


def test_every_mapped_command_exists():
    cmds = _commands()
    for path, command in CLI.items():
        name, *sub = command.split()
        assert name in cmds, f"{path}: no `bounty {name}`"
        if sub:
            assert sub[0] in cmds[name], f"{path}: no `bounty {command}`"


def test_json_is_a_global_flag():
    assert parser().parse_args(["--json", "summary"]).json
