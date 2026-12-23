"""`bounty`: the command line for Bounty. Everything the web app can do, scriptable.

Talks to a Bounty server over HTTP. The server URL and your login live in ~/.config/bounty/cli.json
(override with BOUNTY_URL and BOUNTY_TOKEN). With --json, stdout holds exactly one JSON document.
"""

import argparse
import getpass
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import httpx

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "bounty" / "cli.json"
DEFAULT_URL = "http://127.0.0.1:8777"


class CliError(Exception):
    def __init__(self, message: str, code: int = 1, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status  # the HTTP status, when the server answered


def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2))
    CONFIG.chmod(0o600)


class Api:
    def __init__(self, url: str, token: str | None):
        self.url = url.rstrip("/")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.http = httpx.Client(base_url=self.url, headers=headers, timeout=30)

    def __call__(self, method: str, path: str, raw: bool = False, **kw):
        try:
            r = self.http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise CliError(f"Couldn't reach Bounty at {self.url}: {e}. Is `bounty serve` running?", 3) from e
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            if isinstance(detail, list):
                detail = "; ".join(f"{'.'.join(map(str, d.get('loc', [])))}: {d.get('msg')}" for d in detail)
            raise CliError(str(detail), 4 if r.status_code in (401, 403) else 2, r.status_code)
        return r if raw else r.json()


def api(args) -> Api:
    cfg = load_config()
    url = args.url or os.environ.get("BOUNTY_URL") or cfg.get("url") or DEFAULT_URL
    token = os.environ.get("BOUNTY_TOKEN") or cfg.get("token")
    return Api(url, token)


def find_member(a: Api, who: str) -> dict:
    """A member by name (or id), from the server's member list."""
    for m in a("GET", "/api/members"):
        if m["name"].lower() == who.strip().lower() or str(m["id"]) == who.strip():
            return m
    raise CliError(f"No member called {who}. `bounty members ls` lists them.")


def out(args, value, text: str | None = None) -> None:
    if args.json:
        print(json.dumps(value, indent=2))
    elif text is not None:
        print(text)


def note(args, text: str) -> None:
    if not args.json:
        print(text, file=sys.stderr)


# --- formatting ------------------------------------------------------------------------------------

def fmt_pts(p: float) -> str:
    return f"{p:g}"


def fmt_due(s: str | None) -> str:
    if not s:
        return ""
    t = datetime.fromisoformat(s).astimezone()
    return t.strftime("%a %d %b %H:%M")


def fmt_task(t: dict) -> str:
    mark = {"open": "[ ]", "done": "[~]", "approved": "[x]", "rejected": "[!]", "archived": "[-]"}[t["status"]]
    bits = [f"#{t['id']:<4} {mark} {t['title']}", f"{fmt_pts(t['points'])} pts"]
    if t["due"]:
        bits.append(("OVERDUE " if t["overdue"] else "due ") + fmt_due(t["due"]))
    if t["repeat"]:
        bits.append(f"repeats {t['repeat']}")
    if t.get("scheduledAt"):
        bits.append("planned " + fmt_due(t["scheduledAt"]) + (f" ({t['durationMin']} min)" if t.get("durationMin") else ""))
    if (t.get("priority") or 4) < 4:
        bits.append(f"p{t['priority']}")
    if t["project"]:
        bits.append(f"@{t['project']}")
    if t.get("parentId"):
        bits.append(f"under #{t['parentId']}")
    if t["tags"]:
        bits.append(" ".join("#" + x for x in t["tags"]))
    if t.get("effort"):
        bits.append(f"~{t['effort']} min")
    if t.get("dread"):
        bits.append(f"dread {t['dread']}")
    text = "  ".join(bits)
    if t.get("firstStep"):
        text += f"\n       first step: {t['firstStep']}"
    if t.get("cue"):
        text += f"\n       when: {t['cue']}"
    return text


def parse_due(s: str | None) -> str | None:
    """ISO 8601, +30m / +2h / +3d, or 'today 18:00' / 'tomorrow 9:30' in local time. 'none' clears."""
    if s is None:
        return None
    raw = s.strip()
    s = raw.lower()
    if s in ("", "none"):
        return ""
    local = datetime.now().astimezone()
    if m := re.fullmatch(r"\+(\d+)([mhd])", s):
        n, unit = int(m[1]), m[2]
        unit = {"m": "minutes", "h": "hours", "d": "days"}[unit]
        return (local + timedelta(**{unit: n})).isoformat(timespec="minutes")
    if m := re.fullmatch(r"(today|tomorrow)(?:\s+(\d{1,2})(?::(\d{2}))?)?", s):
        day = local + timedelta(days=1 if m[1] == "tomorrow" else 0)
        h, mi = (int(m[2]), int(m[3] or 0)) if m[2] else (23, 59)
        return day.replace(hour=h, minute=mi, second=0, microsecond=0).isoformat(timespec="minutes")
    try:
        t = datetime.fromisoformat(raw.replace("z", "Z"))
    except ValueError:
        raise CliError(f"Can't read the due time {s!r}. Use ISO 8601, +2h, +3d, 'today 18:00' or 'tomorrow 9:00'.")
    if t.tzinfo is None:
        t = t.replace(tzinfo=local.tzinfo)
    return t.isoformat(timespec="minutes")


def task_fields(args) -> dict:
    d = {}
    for k in ("title", "points", "penalty", "project", "notes", "repeat"):
        v = getattr(args, k, None)
        if v is not None:
            d[k] = v
    if getattr(args, "tag", None) is not None:
        d["tags"] = [] if args.tag == [""] else args.tag
    if getattr(args, "due", None) is not None:
        d["due"] = parse_due(args.due) or None
    if getattr(args, "section", None) is not None:
        d["section"] = args.section
    if getattr(args, "parent", None) is not None:
        d["parentId"] = args.parent or None
    if getattr(args, "priority", None) is not None:
        d["priority"] = args.priority
    if getattr(args, "scheduled", None) is not None:
        d["scheduledAt"] = parse_due(args.scheduled) or None
    if getattr(args, "duration", None) is not None:
        d["durationMin"] = args.duration or None
    if getattr(args, "effort", None) is not None:
        d["effort"] = args.effort or None
    if getattr(args, "dread", None) is not None:
        d["dread"] = args.dread or None
    if getattr(args, "cue", None) is not None:
        d["cue"] = args.cue
    if getattr(args, "first_step", None) is not None:
        d["firstStep"] = args.first_step
    return d


# --- commands --------------------------------------------------------------------------------------

STOP = 3  # seconds to wait for open connections when stopping: /api/events ones never end by themselves


def cmd_serve(args):
    import asyncio

    import uvicorn

    from .app import create_app
    from .calendar_feed import create_calendar_app

    if args.data:
        os.environ["BOUNTY_DATA"] = args.data
    cal_port = args.calendar_port or (int(os.environ["BOUNTY_CALENDAR_PORT"])
                                      if os.environ.get("BOUNTY_CALENDAR_PORT") else None)
    app = create_app()
    note(args, f"Bounty on http://{args.host}:{args.port}")
    if not cal_port:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=STOP)
        return
    # Two listeners in one process, sharing the one Store: the app, and the calendar feed alone (the only
    # port to expose to the internet, e.g. with Tailscale Funnel).
    note(args, f"Calendar feed on http://{args.host}:{cal_port}/cal/<token>.ics")
    servers = [uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="warning",
                                             timeout_graceful_shutdown=STOP)),
               uvicorn.Server(uvicorn.Config(create_calendar_app(app.state.store), host=args.host, port=cal_port,
                                             log_level="warning", lifespan="off"))]

    async def both():
        tasks = [asyncio.create_task(sv.serve()) for sv in servers]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for sv in servers:  # when one stops (Ctrl-C, a port in use), stop the other too
            sv.should_exit = True
        await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(both())


def _password(prompt: str) -> str:
    pw = os.environ.get("BOUNTY_PASSWORD") or getpass.getpass(prompt)
    if not pw:
        raise CliError("A password is needed.")
    return pw


def cmd_setup(args):
    a = api(args)
    r = a("POST", "/api/setup", json={"name": args.name, "password": _password("Choose a password: ")})
    save_config({**load_config(), "url": a.url, "token": r["token"]})
    out(args, r["user"], f"Bounty is set up. You're logged in as {r['user']['name']} (admin).")


def cmd_login(args):
    a = api(args)
    r = a("POST", "/api/login", json={"name": args.name, "password": _password("Password: "), "label": "cli"})
    save_config({**load_config(), "url": a.url, "token": r["token"]})
    out(args, r["user"], f"Logged in to {a.url} as {r['user']['name']} ({r['user']['role']}).")


def cmd_signup(args):
    a = api(args)
    join = args.join
    if join and "#join=" in join:  # the whole link, pasted
        join = join.split("#join=", 1)[1]
    r = a("POST", "/api/signup", json={"name": args.name, "password": _password("Choose a password: "),
                                       "join": join or None, "label": "cli"})
    save_config({**load_config(), "url": a.url, "token": r["token"]})
    out(args, r["user"], f"Welcome to Bounty, {r['user']['name']}. You're logged in to {a.url}.")


def cmd_logout(args):
    api(args)("POST", "/api/logout")
    cfg = load_config()
    cfg.pop("token", None)
    save_config(cfg)
    out(args, {"ok": True}, "Logged out.")


def cmd_add(args):
    t = api(args)("POST", "/api/tasks", json=task_fields(args))
    out(args, t, fmt_task(t))


def cmd_edit(args):
    t = api(args)("PATCH", f"/api/tasks/{args.id}", json=task_fields(args))
    out(args, t, fmt_task(t))


def cmd_rm(args):
    r = api(args)("DELETE", f"/api/tasks/{args.id}")
    out(args, r, f"Removed #{args.id}.")


def cmd_move(args):
    body: dict = {}
    if args.inbox:
        body["projectId"] = None
    elif args.project is not None:
        body["project"] = args.project
    if args.section is not None:
        body["section"] = args.section
    if args.top:
        body["parentId"] = None
    elif args.parent is not None:
        body["parentId"] = args.parent
    if args.index is not None:
        body["index"] = args.index
    if not body:
        raise CliError("Say where: --project, --inbox, --section, --parent, --top or --index.")
    t = api(args)("POST", f"/api/tasks/{args.id}/move", json=body)
    out(args, t, fmt_task(t))


# --- projects, sections, labels -------------------------------------------------------------------------

def _find(items: list[dict], ref: str, what: str) -> dict:
    ref = ref.strip()
    for x in items:
        if str(x["id"]) == ref.lstrip("#"):
            return x
    for x in items:
        if x["name"].lower() == ref.lower().lstrip("@#"):
            return x
    raise CliError(f"No {what} {ref!r}.")


def find_project(a: Api, ref: str) -> dict:
    return _find(a("GET", "/api/projects", params={"archived": "true"}), ref, "project")


def fmt_tree(ps: list[dict]) -> str:
    kids: dict = {}
    for p in ps:
        kids.setdefault(p["parentId"] if any(q["id"] == p["parentId"] for q in ps) else None, []).append(p)
    lines: list[str] = []

    def walk(pid, depth):
        for p in kids.get(pid, []):
            flags = ("*" if p["favorite"] else "") + (" (archived)" if p["archived"] else "")
            lines.append(f"#{p['id']:<4} {'  ' * depth}{p['name']}{' ' + flags if flags else ''}")
            walk(p["id"], depth + 1)
    walk(None, 0)
    return "\n".join(lines)


def cmd_projects_ls(args):
    ps = api(args)("GET", "/api/projects", params={"archived": "true"} if args.archived else {})
    out(args, ps, fmt_tree(ps) or "No projects yet.")


def _project_body(a: Api, args) -> dict:
    body: dict = {}
    if getattr(args, "name", None) is not None:
        body["name"] = args.name
    if args.parent is not None:
        body["parentId"] = None if args.parent in ("", "none") else find_project(a, args.parent)["id"]
    if args.color is not None:
        body["color"] = args.color
    if args.favorite is not None:
        body["favorite"] = args.favorite
    return body


def cmd_projects_add(args):
    a = api(args)
    p = a("POST", "/api/projects", json={**_project_body(a, args), "name": args.project})
    out(args, p, f"Project #{p['id']}: {p['name']}")


def cmd_projects_edit(args):
    a = api(args)
    pid = find_project(a, args.project)["id"]
    body = _project_body(a, args)
    if args.archive is not None:
        body["archived"] = args.archive
    if args.position is not None:
        body["position"] = args.position
    p = a("PATCH", f"/api/projects/{pid}", json=body)
    out(args, p, f"Project #{p['id']}: {p['name']}" + (" (archived)" if p["archived"] else ""))


def cmd_projects_rm(args):
    a = api(args)
    p = find_project(a, args.project)
    r = a("DELETE", f"/api/projects/{p['id']}")
    out(args, r, f"Deleted {p['name']}. Its {r['tasks']} tasks now have no project.")


def cmd_sections_ls(args):
    a = api(args)
    params = {"projectId": find_project(a, args.project)["id"]} if args.project else {}
    ss = a("GET", "/api/sections", params=params)
    names = {p["id"]: p["name"] for p in a("GET", "/api/projects", params={"archived": "true"})}
    out(args, ss, "\n".join(f"#{s['id']:<4} {names.get(s['projectId'], '?')} / {s['name']}" for s in ss) or "No sections.")


def cmd_sections_add(args):
    a = api(args)
    s = a("POST", "/api/sections", json={"projectId": find_project(a, args.project)["id"], "name": args.name})
    out(args, s, f"Section #{s['id']}: {args.project} / {s['name']}")


def cmd_sections_edit(args):
    body = {k: v for k, v in (("name", args.name), ("position", args.position)) if v is not None}
    s = api(args)("PATCH", f"/api/sections/{args.id}", json=body)
    out(args, s, f"Section #{s['id']}: {s['name']}")


def cmd_sections_rm(args):
    r = api(args)("DELETE", f"/api/sections/{args.id}")
    out(args, r, f"Deleted section #{args.id}. Its tasks stay in the project.")


def find_label(a: Api, ref: str) -> dict:
    return _find(a("GET", "/api/labels"), ref, "label")


def cmd_labels_ls(args):
    ls = api(args)("GET", "/api/labels")
    out(args, ls, "\n".join(f"#{x['id']:<4} #{x['name']}" + (" *" if x["favorite"] else "") for x in ls) or "No labels yet.")


def cmd_labels_add(args):
    body = {"name": args.label, **({"color": args.color} if args.color is not None else {}),
            **({"favorite": args.favorite} if args.favorite is not None else {})}
    x = api(args)("POST", "/api/labels", json=body)
    out(args, x, f"Label #{x['id']}: #{x['name']}")


def cmd_labels_edit(args):
    a = api(args)
    lid = find_label(a, args.label)["id"]
    body = {k: v for k, v in (("name", args.name), ("color", args.color), ("favorite", args.favorite),
                              ("position", args.position)) if v is not None}
    x = a("PATCH", f"/api/labels/{lid}", json=body)
    out(args, x, f"Label #{x['id']}: #{x['name']}")


def cmd_labels_rm(args):
    a = api(args)
    x = find_label(a, args.label)
    r = a("DELETE", f"/api/labels/{x['id']}")
    out(args, r, f"Deleted #{x['name']} (taken off {r['tasks']} tasks).")


DOTS = {"hit": "●", "late": "◐", "miss": "○", "rejected": "✕"}


def fmt_streak(s: dict) -> str:
    dots = "".join(DOTS[o] for o in s["outcomes"][-10:]) or "-"
    line = f"{s['title']:<24} {dots:<10}  streak {s['current']}  best {s['best']}"
    if s["recent"]["of"]:
        line += f"  {s['recent']['hits']} of the last {s['recent']['of']}"
    return line + (f"  next {fmt_due(s['next']['due'])}" if s["next"] and s["next"]["due"] else "")


def cmd_streaks(args):
    ss = api(args)("GET", "/api/streaks", params={"ended": "true"} if args.all else {})
    out(args, ss, "\n".join(fmt_streak(s) for s in ss) + ("\n● on time  ◐ late  ○ missed  ✕ rejected" if ss else "")
        or "No repeating tasks yet.")


def cmd_ls(args):
    params = {k: v for k, v in {"status": None if args.all else (args.status or "active"),
                                "project": args.project, "tag": args.tag, "q": args.search,
                                "priority": args.priority, "sort": args.sort}.items() if v}
    if args.inbox:
        params["projectId"] = 0
    ts = api(args)("GET", "/api/tasks", params=params)
    out(args, ts, "\n".join(fmt_task(t) for t in ts) or "No tasks.")


def cmd_show(args):
    t = api(args)("GET", f"/api/tasks/{args.id}")
    text = fmt_task(t) + (f"\n\n{t['notes']}" if t["notes"] else "")
    if t["reviewNote"]:
        text += f"\nReview: {t['reviewNote']}"
    out(args, t, text)


def _wallet_line(w: dict) -> str:
    line = f"Balance: {fmt_pts(w['balance'])} pts"
    if not w["canSpend"]:
        line += "  -- apps are locked until you earn more"
    return line


def cmd_done(args):
    r = api(args)("POST", f"/api/tasks/{args.id}/done")
    out(args, r, f"{fmt_task(r['task'])}\n{_wallet_line(r['wallet'])}")


def cmd_undo(args):
    r = api(args)("POST", f"/api/tasks/{args.id}/undo")
    out(args, r, f"{fmt_task(r['task'])}\n{_wallet_line(r['wallet'])}")


def fmt_offer(o: dict) -> str:
    mark = {"pending": "[?]", "accepted": "[x]", "declined": "[-]", "withdrawn": "[-]"}[o["status"]]
    bits = [f"#{o['id']:<4} {mark} {o['title']}", f"{fmt_pts(o['points'])} pts", f"from {o['from']}"]
    if o["penalty"]:
        bits.append(f"-{fmt_pts(o['penalty'])} if missed")
    if o["due"]:
        bits.append("due " + fmt_due(o["due"]))
    if o["status"] != "pending":
        bits.append(o["status"])
    return "  ".join(bits)


def cmd_offers_ls(args):
    os_ = api(args)("GET", "/api/offers", params={} if args.all else {"status": "pending"})
    out(args, os_, "\n".join(fmt_offer(o) for o in os_) or "No offers waiting.")


def cmd_offers_send(args):
    d = task_fields(args)
    d.pop("repeat", None)
    if args.idem_key:
        d["idem_key"] = args.idem_key
    if args.to:
        d["to"] = args.to
    a = api(args)
    if args.shared:
        from .together_cli import find_shared
        d.pop("project", None)
        d["projectId"] = find_shared(a, args.shared)["id"]
    o = a("POST", "/api/offers", json=d)
    out(args, o, f"Offered: {fmt_offer(o)}")


def cmd_offers_accept(args):
    changes = {}
    if args.points is not None:
        changes["points"] = args.points
    if args.penalty is not None:
        changes["penalty"] = args.penalty
    if args.due is not None:
        changes["due"] = parse_due(args.due) or None
    r = api(args)("POST", f"/api/offers/{args.id}/accept", json=changes)
    out(args, r, f"Accepted: {fmt_task(r['task'])}")


def cmd_offers_decline(args):
    o = api(args)("POST", f"/api/offers/{args.id}/decline", json={"note": args.note or ""})
    out(args, o, f"Declined: {o['title']}")


def cmd_offers_withdraw(args):
    o = api(args)("POST", f"/api/offers/{args.id}/withdraw")
    out(args, o, f"Withdrew: {o['title']}")


def cmd_invites_ls(args):
    iv = api(args)("GET", "/api/invites")
    out(args, iv, "\n".join(f"#{i['id']:<3} {i['label']:<20}" + ("  REVOKED" if i["revoked"] else "") for i in iv)
        or "No invite links.")


def cmd_invites_add(args):
    a = api(args)
    i = a("POST", "/api/invites", json={"label": args.label})
    out(args, {**i, "url": a.url + i["path"]},
        f"Anyone with this link can offer you tasks (you accept or decline each one):\n{a.url + i['path']}")


def cmd_invites_revoke(args):
    api(args)("DELETE", f"/api/invites/{args.id}")
    out(args, {"ok": True}, f"Revoked invite link #{args.id}.")


def fmt_join_link(j: dict) -> str:
    state = ("active" if j["active"] else "revoked" if j["revoked"] else "used" if j["usedBy"] else "expired")
    return f"#{j['id']:<3} {j['label'] or '-':<20} {state:<8} until {j['expires'][:10]}"


def cmd_join_ls(args):
    js = api(args)("GET", "/api/join-links")
    out(args, js, "\n".join(fmt_join_link(j) for j in js) or "No join links.")


def cmd_join_add(args):
    a = api(args)
    j = a("POST", "/api/join-links", json={"label": args.label or ""})
    url = a.url + j["path"]
    out(args, {**j, "url": url}, f"Whoever opens this link can create an account, once, within 7 days:\n{url}")


def cmd_join_revoke(args):
    api(args)("DELETE", f"/api/join-links/{args.id}")
    out(args, {"ok": True}, f"Revoked join link #{args.id}.")


# Captures that couldn't be sent (no connection) wait in a file and go out, in order, next time.
def queue_path() -> Path:
    return CONFIG.with_name("queue.json")


def load_queue() -> list[dict]:
    try:
        v = json.loads(queue_path().read_text())
        return v if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


def save_queue(items: list[dict]) -> None:
    path = queue_path()
    if not items:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, indent=2))
    path.chmod(0o600)


def send_capture(a: Api, item: dict) -> dict:
    body = {"text": item["text"], "idem_key": item["key"], "at": item["at"]}
    if item.get("literal"):
        body["parse"] = False
    return a("POST", "/api/capture", json=body)


def flush_queue(a: Api) -> dict:
    """Send the waiting captures, oldest first. Stops at the first one that can't go (offline, logged out or a
    server error: the rest wait); a line the server refuses outright is dropped and reported."""
    res: dict = {"sent": [], "dropped": [], "waiting": 0}
    items = load_queue()
    while items:
        try:
            res["sent"].append(send_capture(a, items[0]))
        except CliError as e:
            if e.code in (3, 4) or (e.status or 0) >= 500 or e.status in (408, 429):
                break
            res["dropped"].append({"text": items[0]["text"], "error": str(e)})
        items.pop(0)
        save_queue(items)
    res["waiting"] = len(items)
    return res


def cmd_inbox_add(args):  # a line like: gym mon wed fri 6pm 40p #health
    a = api(args)
    flush_queue(a)  # anything saved earlier goes first, so the order holds
    item = {"text": " ".join(args.text), "key": args.idem_key or str(uuid.uuid4()),
            "at": datetime.now().astimezone().isoformat(timespec="seconds"), "literal": args.literal}
    try:
        i = send_capture(a, item)
    except CliError as e:
        if e.code != 3:
            raise
        save_queue([*load_queue(), item])
        out(args, {"queued": True, "text": item["text"], "key": item["key"], "waiting": len(load_queue())},
            "Can't reach Bounty. Saved; it will be sent next time (or run `bounty inbox sync`).")
        return
    out(args, i, f"Added: {fmt_task(i['task'])}" if i["task"] else f"Captured #{i['id']}: {i['text']}")


def cmd_inbox_sync(args):
    r = flush_queue(api(args))
    out(args, r, f"Sent {len(r['sent'])}, dropped {len(r['dropped'])}, {r['waiting']} still waiting."
        + "".join(f"\n  dropped {d['text']!r}: {d['error']}" for d in r["dropped"]))


def cmd_parse(args):
    r = api(args)("POST", "/api/parse", json={"text": " ".join(args.text)})
    bits = [f"title: {r['title']!r}", *(f"{k}: {r[k]}" for k in ("points", "penalty", "due", "repeat", "project") if r[k] is not None)]
    if r["tags"]:
        bits.append("tags: " + " ".join("#" + t for t in r["tags"]))
    if r.get("duePast"):
        bits.append("warning: that due time has already passed" + (f"; did you mean {r['dueSuggest']}?" if r.get("dueSuggest") else ""))
    if r.get("suggested"):
        s = r["suggested"]
        bits.append(f"suggested points: {s['points']:g} (from {s['seen']} of your tasks with the {s['basis']})")
    out(args, r, "\n".join(bits))


def cmd_inbox_ls(args):
    items = api(args)("GET", "/api/capture")
    out(args, items, "\n".join(f"#{i['id']:<4} {i['text']}" + (f"  (usually {i['suggested']['points']:g} pts)" if i.get("suggested") else "")
                                for i in items) or "Inbox is empty.")


def cmd_inbox_file(args):
    d = task_fields(args)
    r = api(args)("POST", f"/api/capture/{args.id}/file", json=d)
    out(args, r, f"Filed: {fmt_task(r['task'])}")


def cmd_inbox_rm(args):
    i = api(args)("DELETE", f"/api/capture/{args.id}")
    out(args, i, f"Discarded #{i['id']}: {i['text']}")


def cmd_balance(args):
    w = api(args)("GET", "/api/wallet")
    out(args, w, _wallet_line(w))


def cmd_summary(args):
    s = api(args)("GET", "/api/summary")
    c = s["counts"]
    parts = [f"{c['overdue']} overdue" if c["overdue"] else "", f"{c['today']} due today",
             f"{c['upcoming']} in the next 7 days", f"{c['needsYou']} need you" if c["needsYou"] else ""]
    out(args, s, _wallet_line(s["wallet"]) + "\n" + ", ".join(p for p in parts if p) + ".")


def cmd_sync(args):
    r = api(args)("GET", "/api/sync", params={k: v for k, v in (("since", args.since), ("structure", args.structure))
                                              if v})
    lines = [fmt_task(t) for t in r["tasks"]] + [f"#{i:<4} finished or gone" for i in r["gone"]]
    out(args, r, "\n".join(lines) + ("\n" if lines else "Nothing changed. ") + f"token {r['token']}")


def cmd_history(args):
    es = api(args)("GET", "/api/ledger", params={"limit": args.limit})
    lines = []
    for e in es:
        what = (e["task"] or {}).get("title") or e["item"] or ""
        if e["app"]:
            what = f"{e['app']['name']}: {what}".rstrip(": ")
        lines.append(f"{fmt_due(e['at']):<17} {e['kind']:<8} {e['points']:+9.2f}  {what}"
                     + (f"  ({e['note']})" if e["note"] else ""))
    out(args, es, "\n".join(lines) or "No history yet.")


def cmd_adjust(args):
    w = api(args)("POST", "/api/ledger/adjust", json={"points": args.points, "note": args.note})
    out(args, w, _wallet_line(w))


def cmd_apps_ls(args):
    r = api(args)("GET", "/api/apps")
    lines = [f"#{a['id']:<3} {a['name']:<20} spent {fmt_pts(a['spent'])} pts"
             + ("  REVOKED" if a["revoked"] else f"  last seen {fmt_due(a['lastSeen']) or 'never'}")
             for a in r["apps"]]
    lines += [f"waiting: {p['name']} with code {p['code']}  (bounty apps approve {p['code']})" for p in r["pending"]]
    out(args, r, "\n".join(lines) or "No apps paired.")


def cmd_apps_approve(args):
    r = api(args)("POST", "/api/apps/approve", json={"code": args.code, "approve": True})
    out(args, r, f"Paired {r['name']}.")


def cmd_apps_deny(args):
    r = api(args)("POST", "/api/apps/approve", json={"code": args.code, "approve": False})
    out(args, r, f"Declined {r['name']}.")


def cmd_apps_revoke(args):
    api(args)("DELETE", f"/api/apps/{args.id}")
    out(args, {"ok": True}, f"Revoked app #{args.id}. It can't spend points any more.")


def cmd_partner_add(args):
    u = api(args)("POST", "/api/users", json={"name": args.name, "password": _password(f"Password for {args.name}: ")})
    out(args, u, f"{u['name']} is a member now. They become your accountability partner when they accept.")


def fmt_member(m: dict) -> str:
    marks = [x for x, on in (("you added them", m.get("isContact")), ("can offer them tasks", m.get("canOffer")),
                             ("blocked", m.get("isBlocked")), ("closed", m.get("disabled"))) if on]
    return f"#{m['id']:<3} {m['name']:<16} {m['role']:<7}" + (f"  ({', '.join(marks)})" if marks else "")


def cmd_members_ls(args):
    ms = api(args)("GET", "/api/members")
    out(args, ms, "\n".join(fmt_member(m) for m in ms))


def cmd_members_add(args):
    m = api(args)("POST", "/api/members", json={"name": args.name, "password": _password(f"Password for {args.name}: ")})
    out(args, m, f"Added {m['name']}. They log in with that name and password.")


def cmd_members_rm(args):
    a = api(args)
    m = find_member(a, args.name)
    a("DELETE", f"/api/members/{m['id']}")
    out(args, {"ok": True, "id": m["id"]}, f"Removed {m['name']}.")


def cmd_members_close(args):
    a = api(args)
    m = find_member(a, args.name)
    r = a("POST", f"/api/members/{m['id']}/close")
    out(args, r, f"Closed {m['name']}'s account. Their data is kept; `bounty members reopen {m['name']}` undoes it.")


def cmd_members_reopen(args):
    a = api(args)
    m = find_member(a, args.name)
    r = a("POST", f"/api/members/{m['id']}/reopen")
    out(args, r, f"Reopened {m['name']}'s account. Nothing that fell due while it was closed is charged.")


def cmd_members_hand_over(args):
    r = api(args)("POST", "/api/admin/hand-over", json={"member": args.name, "password": _password("Your password: ")})
    out(args, r, f"{r['name']} is the admin now. You're a member.")


def fmt_me(me: dict) -> str:
    lines = [f"You are {me['user']['name']}" + (" (admin)." if me["isAdmin"] else "."),
             f"Your accountability partner: {me['partner']['name']} (hears when you miss a task, except #private ones)"
             if me["partner"] else "You have no accountability partner."]
    if me.get("partnerPending"):
        lines.append(f"You asked {me['partnerPending']['name']} to be your partner; they haven't answered yet.")
    for r in me.get("partnerRequests") or []:
        lines.append(f"{r['name']} asked you to be their partner: `bounty partner accept {r['name']}` or `decline`.")
    if me["partnerOf"]:
        lines.append("You're the partner of: " + ", ".join(m["name"] for m in me["partnerOf"]))
    return "\n".join(lines)


def cmd_partner_accept(args):
    me = api(args)("POST", f"/api/partner/requests/{args.name}/accept")
    out(args, me, f"You're {args.name}'s accountability partner now.")


def cmd_partner_decline(args):
    me = api(args)("POST", f"/api/partner/requests/{args.name}/decline")
    out(args, me, f"Declined. {args.name} is told.")


def cmd_partner_leave(args):
    me = api(args)("DELETE", f"/api/partner/of/{args.name}")
    out(args, me, f"You aren't {args.name}'s partner any more. They're told.")


def cmd_blocks_ls(args):
    bs = api(args)("GET", "/api/blocks")
    out(args, bs, "\n".join(f"#{b['id']:<3} {b['name']}" for b in bs) or "You haven't blocked anyone.")


def cmd_blocks_add(args):
    bs = api(args)("POST", "/api/blocks", json={"member": args.name})
    out(args, bs, f"Blocked {args.name}. They aren't told.")


def cmd_blocks_rm(args):
    bs = api(args)("DELETE", f"/api/blocks/{args.name}")
    out(args, bs, f"Unblocked {args.name}.")


# --- your account: name, password, sign-ins, closing -------------------------------------------------

def cmd_account_show(args):
    me = api(args)("GET", "/api/me")
    out(args, me, fmt_me(me))


def cmd_account_rename(args):
    me = api(args)("PATCH", "/api/me", json={"name": args.name})
    out(args, me, f"You're {me['user']['name']} now. Log in with that name.")


def cmd_account_close(args):
    r = api(args)("POST", "/api/account/close", json={"password": _password("Your password: ")})
    cfg = load_config()
    cfg.pop("token", None)
    save_config(cfg)
    out(args, r, "Your account is closed. Your data is kept; the admin can reopen it.")


def cmd_account_delete(args):
    r = api(args)("DELETE", "/api/account", json={"password": _password("Your password: ")})
    cfg = load_config()
    cfg.pop("token", None)
    save_config(cfg)
    out(args, r, "Your account is deleted.")


def _new_password(prompt: str) -> str:
    pw = os.environ.get("BOUNTY_NEW_PASSWORD")
    if pw:
        return pw
    pw = getpass.getpass(prompt)
    if pw != getpass.getpass("Again: "):
        raise CliError("The two passwords don't match.")
    return pw


def cmd_password_change(args):
    r = api(args)("POST", "/api/password", json={"current": _password("Current password: "),
                                                 "new": _new_password("New password: ")})
    out(args, r, "Password changed. Your other sign-ins were ended; this one stays.")


def _reset_text(r: dict, base: str) -> str:
    return (f"Send {r['member']['name']} this link; it's shown only now and works once, for 24 hours:\n"
            f"{base.rstrip('/')}{r['path']}\n(or: bounty password reset {r['token']})")


def cmd_password_link(args):
    a = api(args)
    r = a("POST", "/api/password/reset-links", json={"member": args.name})
    out(args, r, _reset_text(r, a.url))


def cmd_password_reset(args):
    a = api(args)
    token = args.link.split("#reset=", 1)[1] if "#reset=" in args.link else args.link.strip()
    if not a("GET", f"/api/password/reset/{token}").get("valid"):
        raise CliError("That reset link has been used or has expired. Ask the admin for a new one.")
    r = a("POST", "/api/password/reset", json={"token": token, "password": _new_password("New password: ")})
    save_config({**load_config(), "url": a.url, "token": r["token"]})
    out(args, r["user"], f"Password set. You're logged in to {a.url} as {r['user']['name']}.")


def cmd_recover(args):
    """On the server itself: a reset link for anyone, the admin included, straight from the database."""
    from . import accounts
    from .db import Store
    data = Path(args.data or os.environ.get("BOUNTY_DATA") or Path.home() / ".bounty")
    db = data / "bounty.db"
    if not db.is_file():
        raise CliError(f"No Bounty database at {db}. Pass --data with the server's data folder.")
    store = Store(db)
    try:
        r = accounts.create_reset(store, None, args.name)
    except ValueError as e:
        raise CliError(str(e)) from None
    out(args, r, _reset_text(r, store.setting("publicUrl") or "http://<your Bounty address>"))


def fmt_session(s: dict) -> str:
    what = s["label"] or "web"
    if s["agent"]:
        what += f" ({s['agent'][:50]})"
    return f"#{s['id']:<4} {what:<60} last used {fmt_due(s['lastUsed'])}" + ("  <- this one" if s["current"] else "")


def cmd_sessions_ls(args):
    ss = api(args)("GET", "/api/sessions")
    out(args, ss, "\n".join(fmt_session(s) for s in ss))


def cmd_sessions_end(args):
    r = api(args)("DELETE", f"/api/sessions/{args.id}")
    out(args, r, f"Ended sign-in #{args.id}.")


def cmd_sessions_end_others(args):
    r = api(args)("POST", "/api/sessions/end-others")
    out(args, r, f"Ended {r['ended']} other sign-in{'s' if r['ended'] != 1 else ''}.")


def cmd_partner_show(args):
    me = api(args)("GET", "/api/me")
    out(args, me, fmt_me(me))


def cmd_partner_set(args):
    me = api(args)("PUT", "/api/partner", json={"partner": args.name})
    out(args, me, fmt_me(me))


def cmd_partner_clear(args):
    me = api(args)("DELETE", "/api/partner")
    out(args, me, fmt_me(me))


def fmt_failure(f: dict, partner_id: int | None = None) -> str:
    outcome = {"open": "still open", "doneLate": "done late", "gone": "deleted"}[f["outcome"]]
    bits = [f"{fmt_due(f['due']):<17} {f['title']}", outcome]
    if f["penalty"]:
        bits.append(f"-{fmt_pts(f['penalty'])} pts")
    if partner_id is not None and f["givenBy"] == partner_id:
        bits.append("you gave it")
    elif f["givenName"]:
        bits.append(f"from {f['givenName']}")
    if f["private"]:
        bits.append("private")
    return "  ".join(bits)


def cmd_partner_failures(args):
    a = api(args)
    r = a("GET", "/api/partner/failures", params={"limit": args.limit})
    me = a("GET", "/api/me")["user"]["id"]
    blocks = []
    for m in r["members"]:
        rows = [fmt_failure(f, me) for f in m["failures"]]
        blocks.append(f"{m['name']}:\n" + ("\n".join("  " + x for x in rows) if rows else "  nothing missed"))
    if not args.keep_new:
        a("POST", "/api/partner/failures/seen")
    out(args, r, "\n\n".join(blocks) or "Nobody has chosen you as their accountability partner.")


def cmd_failures(args):
    fs = api(args)("GET", "/api/failures", params={"limit": args.limit})
    out(args, fs, "\n".join(fmt_failure(f) for f in fs) or "Nothing missed. (Your partner sees this list, minus private tasks.)")


def cmd_contacts_ls(args):
    cs = api(args)("GET", "/api/contacts")
    out(args, cs, "\n".join(f"#{c['id']:<3} {c['name']}" for c in cs)
        or "You haven't added anyone. Only your partner can offer you tasks.")


def cmd_contacts_add(args):
    cs = api(args)("POST", "/api/contacts", json={"member": args.name})
    out(args, cs, f"Added {args.name}: they can offer you tasks now.")


def cmd_contacts_rm(args):
    cs = api(args)("DELETE", f"/api/contacts/{args.name}")
    out(args, cs, f"Removed {args.name}: they can't offer you tasks any more.")


def cmd_settings_get(args):
    s = api(args)("GET", "/api/settings")
    out(args, s, "\n".join(f"{k} = {'' if v is None else v}" for k, v in s.items()))


def cmd_settings_set(args):
    v: object = args.value
    if args.key == "reminderMinutes":
        v = int(args.value)
    s = api(args)("PATCH", "/api/settings", json={args.key: v})
    out(args, s, f"{args.key} = {s.get(args.key)}")


def cmd_notify_ls(args):
    ns = api(args)("GET", "/api/notifications", params={"since": args.since})
    out(args, ns, "\n".join(f"#{n['id']}  {n['at'][:16].replace('T', ' ')}  {n['title']}"
                             + (f" — {n['body']}" if n.get("body") else "") for n in ns) or "No notifications.")


def cmd_notify_test(args):
    out(args, api(args)("POST", "/api/notifications/test"), "Sent a test notification.")


def cmd_export(args):
    r = api(args)("GET", "/api/export", raw=True, params={"format": args.format})
    if args.output:
        Path(args.output).write_bytes(r.content)
        out(args, {"file": str(Path(args.output).resolve()), "format": args.format, "bytes": len(r.content)},
            f"Exported to {args.output} ({len(r.content)} bytes).")
    elif args.json:
        print(json.dumps(r.json(), indent=2) if args.format == "json" else json.dumps({"format": "csv", "content": r.text}))
    else:
        sys.stdout.write(r.text)


def cmd_import(args):
    path = Path(args.file)
    try:
        data = path.read_bytes()
    except OSError as e:
        raise CliError(f"Can't read {args.file}: {e.strerror}.") from None
    params = {"format": args.format, "filename": path.name, "dryRun": "true" if args.dry_run else "false"}
    for k, v in (("defaultPoints", args.points), ("penalty", args.penalty), ("project", args.project)):
        if v is not None:
            params[k] = v
    r = api(args)("POST", "/api/import", params=params, content=data,
                  headers={"Content-Type": "application/json" if data.lstrip()[:1] == b"{" else "text/csv"})
    lines = [f"{'Would import' if r['dryRun'] else 'Imported'} ({r['format']}): {r['created']} tasks, "
             f"{r['inboxed']} to the inbox, {r['skipped']} skipped."]
    for i in r["items"]:
        if i["action"] == "skip":
            lines.append(f"  skip  {i['title']}  ({i['reason']})")
        elif args.dry_run or args.verbose:
            lines.append(f"  {i['action']:<6}{i['title']}" + (f"  {fmt_pts(i['points'])} pts" if i.get("points") else ""))
    lines += [f"  note: {w}" for w in r["warnings"]]
    out(args, r, "\n".join(lines))


def fmt_template(t: dict) -> str:
    total = sum(e.get("points", 0) for e in t["tasks"])
    return f"#{t['id']:<3} {t['name']:<24} {t['count']} task{'' if t['count'] == 1 else 's'}, {fmt_pts(total)} pts"


def cmd_templates_ls(args):
    ts = api(args)("GET", "/api/templates")
    out(args, ts, "\n".join(fmt_template(t) for t in ts) or "No templates. Save one with `bounty templates save NAME --project P`.")


def cmd_templates_save(args):
    if args.project is None and not args.task:
        raise CliError("Say which tasks: --project NAME, or --task ID (repeat it).")
    t = api(args)("POST", "/api/templates", json={"name": args.name, "project": args.project, "taskIds": args.task,
                                                   "replace": args.replace})
    out(args, t, f"Saved {fmt_template(t)}")


def cmd_templates_apply(args):
    r = api(args)("POST", f"/api/templates/{args.ref}/apply",
                  json={"project": args.project, "idem_key": args.idem_key or str(uuid.uuid4())})
    out(args, r, f"Applied {r['template']['name']}:\n" + "\n".join(fmt_task(t) for t in r["tasks"]))


def cmd_templates_share(args):
    r = api(args)("POST", f"/api/templates/{args.ref}/share", json={"to": args.to})
    out(args, r, f"Sent {r['to']['name']} a copy: “{r['name']}”.")


def cmd_templates_rm(args):
    r = api(args)("DELETE", f"/api/templates/{args.ref}")
    out(args, r, f"Deleted template {r['name']}.")


def fmt_size(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB"


def cmd_backup_now(args):
    b = api(args)("POST", "/api/backup")
    out(args, b, f"Backed up to backups/{b['name']} ({fmt_size(b['size'])}).")


def cmd_backup_mine(args):
    bs = api(args)("GET", "/api/backups/mine")
    out(args, bs, "\n".join(f"{b['name']:<30} {fmt_due(b['created'])}" for b in bs)
        or "No backups yet.")


def cmd_backup_restore(args):
    """Your own data from a backup: open tasks and inbox items that aren't here any more come back."""
    a = api(args)
    doc = a("GET", f"/api/backups/{args.name}/export", raw=True).content
    if args.output:
        Path(args.output).write_bytes(doc)
    r = a("POST", "/api/import", content=doc, headers={"Content-Type": "application/json"},
          params={"format": "bounty", "dryRun": "true" if args.dry_run else "false", "filename": args.name})
    out(args, r, f"{'Would bring back' if r['dryRun'] else 'Brought back'} {r['created']} tasks and {r['inboxed']}"
        f" inbox items from {args.name}; {r['skipped']} skipped (still here, or finished).")


def cmd_backup_ls(args):
    bs = api(args)("GET", "/api/backups")
    out(args, bs, "\n".join(f"{b['name']:<30} {fmt_size(b['size']):>9}  {fmt_due(b['created'])}" for b in bs)
        or "No backups yet. One is made each day; `bounty backup now` makes one now.")


def _feed_text(f: dict) -> str:
    where = f.get("url") or f.get("path")
    text = f"Calendar feed #{f['id']} ({f['privacy']}). Subscribe to this URL; it's shown only now:\n{where}"
    if not f.get("url"):
        text += ("\nThat's the path on the calendar port. Set its public address with"
                 " `bounty settings set calendarUrl https://...` to get the full URL.")
    return text


def cmd_calendar_ls(args):
    r = api(args)("GET", "/api/calendar/feeds")
    out(args, r, "\n".join(f"#{f['id']:<3} {f['privacy']:<6} made {fmt_due(f['created'])}" for f in r["feeds"])
        or "No calendar feeds. `bounty calendar add` makes one.")


def cmd_calendar_add(args):
    f = api(args)("POST", "/api/calendar/feeds", json={"privacy": args.privacy})
    out(args, f, _feed_text(f))


def cmd_calendar_set(args):
    f = api(args)("PATCH", f"/api/calendar/feeds/{args.id}", json={"privacy": args.privacy})
    out(args, f, f"Feed #{f['id']} now shows: {f['privacy']}.")


def cmd_calendar_regenerate(args):
    f = api(args)("POST", f"/api/calendar/feeds/{args.id}/regenerate")
    out(args, f, "The old link stopped working. " + _feed_text(f))


def cmd_calendar_revoke(args):
    f = api(args)("DELETE", f"/api/calendar/feeds/{args.id}")
    out(args, f, f"Revoked calendar feed #{f['id']}. Calendars using it stop updating.")


# --- AI (optional; off until the owner adds a Claude API key) ----------------------------------------

def fmt_preview(r: dict) -> str:
    req = r["request"]
    text = f"This is what would be sent to Anthropic (nothing was sent):\n{req['method']} {req['url']}"
    return text + ("\n" + json.dumps(req["body"], indent=2) if req["body"] is not None else "")


def cmd_ai_status(args):
    s = api(args)("GET", "/api/ai")
    out(args, s, (f"AI is on, using {s['model']}." if s["enabled"] else
                  "AI is off. Turn it on with `bounty ai key set` (needs a Claude API key).") + f"\n{s['sends']}")


def cmd_ai_key_set(args):
    if sys.stdin.isatty():
        key = getpass.getpass("Claude API key (from console.anthropic.com): ").strip()
    else:
        key = sys.stdin.readline().strip()
    if not key:
        raise CliError("No key given.")
    body = {"key": key, **({"model": args.model} if args.model else {})}
    s = api(args)("PATCH", "/api/ai", json=body)
    out(args, s, f"AI is on, using {s['model']}. Try `bounty ai test`.")


def cmd_ai_key_clear(args):
    s = api(args)("PATCH", "/api/ai", json={"key": None})
    out(args, s, "Removed the key. AI is off; nothing is sent to Anthropic.")


def cmd_ai_limit(args):
    n = None if args.limit.lower() in ("none", "off", "unlimited") else int(args.limit)
    s = api(args)("PATCH", "/api/ai", json={"dailyLimit": n})
    out(args, s, f"Each member may make {s['dailyLimit']} AI requests a day." if s["dailyLimit"]
        else "Members' AI requests aren't limited.")


def cmd_ai_model(args):
    s = api(args)("PATCH", "/api/ai", json={"model": args.model})
    out(args, s, f"AI model: {s['model']}")


def cmd_ai_test(args):
    r = api(args)("POST", "/api/ai/test", json={"preview": args.preview})
    out(args, r, fmt_preview(r) if r["preview"] else f"The key works with {r['name']}.")


def fmt_proposal(p: dict) -> str:
    r = p["parsed"]
    bits = [f"title: {r['title']}"]
    bits += [f"{k}: {fmt_due(r[k]) if k == 'due' else r[k]}" for k in ("points", "due", "repeat", "project") if r[k]]
    if r["tags"]:
        bits.append(" ".join("#" + t for t in r["tags"]))
    return f"{p['line']}\n    " + "  ".join(bits) + ("" if p["becomes"] == "task" else "  (inbox: no points yet)")


def cmd_ai_assist(args):
    a = api(args)
    r = a("POST", "/api/ai/assist", json={"text": " ".join(args.text), "preview": args.preview})
    if r["preview"]:
        return out(args, r, fmt_preview(r))
    added = []
    if args.add:
        for p in r["proposals"]:
            added.append(send_capture(a, {"text": p["line"], "key": str(uuid.uuid4()),
                                          "at": datetime.now().astimezone().isoformat(timespec="seconds")}))
        r = {**r, "added": added}
    lines = [fmt_proposal(p) for p in r["proposals"]] or ["No tasks found in that."]
    if r["note"]:
        lines.append(f"Note: {r['note']}")
    if args.add:
        lines.append(f"Added {sum(1 for i in added if i['task'])} tasks, {sum(1 for i in added if not i['task'])} to your inbox.")
    elif r["proposals"]:
        lines.append("Nothing was added. Run again with --add to capture these.")
    out(args, r, "\n".join(lines))


def cmd_ai_filter(args):
    r = api(args)("POST", "/api/ai/filter", json={"text": " ".join(args.text), "preview": args.preview})
    if r["preview"]:
        return out(args, r, fmt_preview(r))
    q = " ".join(f"{k}={v}" for k, v in r["params"].items())
    out(args, r, f"{r['explanation']}  ({q or 'everything'})\n" + ("\n".join(fmt_task(t) for t in r["tasks"]) or "No tasks."))


def cmd_ai_first_step(args):
    a = api(args)
    r = a("POST", "/api/ai/first-step", json={"taskId": args.id, "preview": args.preview})
    if r.get("preview"):
        out(args, r, json.dumps(r["request"], indent=2))
        return
    if args.save:
        r["task"] = a("PATCH", f"/api/tasks/{args.id}", json={"firstStep": r["firstStep"]})
    out(args, r, f"First step: {r['firstStep']}" + ("  (saved)" if args.save else ""))


def add_ai_commands(cmd, actions) -> None:
    act = actions(cmd("ai", None, "optional Claude features: turn free text into tasks, ask for a list in English"),
                  "action")
    act("status", cmd_ai_status, "is AI on, which model, and what it sends")
    k = act("key", None, "the Claude API key (owner only; never shown again)")
    ks = k.add_subparsers(dest="keyaction", required=True, metavar="action")
    a = ks.add_parser("set", help="set the key (typed, or piped on stdin)", description="set the key (typed, or piped on stdin)")
    a.add_argument("--model", help="e.g. claude-haiku-5-5 (default), claude-opus-5-5")
    a.set_defaults(fn=cmd_ai_key_set)
    ks.add_parser("clear", help="remove the key: AI is off").set_defaults(fn=cmd_ai_key_clear)
    act("limit", cmd_ai_limit, "admin: AI requests each member may make a day").add_argument(
        "limit", help="a number, or none")
    act("model", cmd_ai_model, "choose the model").add_argument("model", help="claude-haiku-5-5, claude-sonnet-5-5 or claude-opus-5-5")
    act("test", cmd_ai_test, "check the key with one free call").add_argument("--preview", action="store_true")
    a = act("assist", cmd_ai_assist, "turn free text into proposed tasks (nothing is added without --add)")
    a.add_argument("text", nargs="+")
    a.add_argument("--preview", action="store_true", help="show what would be sent, send nothing")
    a.add_argument("--add", action="store_true", help="capture every proposal (with points: a task; without: the inbox)")
    a = act("first-step", cmd_ai_first_step, "suggest one first step (under five minutes) for a task; --save keeps it")
    a.add_argument("id", type=int)
    a.add_argument("--preview", action="store_true", help="show what would be sent, send nothing")
    a.add_argument("--save", action="store_true", help="make it the task's first step")
    a = act("filter", cmd_ai_filter, "list tasks described in English, e.g. 'overdue work tasks'")
    a.add_argument("text", nargs="+")
    a.add_argument("--preview", action="store_true", help="show what would be sent, send nothing")


# --- parser ----------------------------------------------------------------------------------------

def add_task_args(p, new: bool, full: bool = True):
    if new:
        p.add_argument("title")
        p.add_argument("-p", "--points", type=float, required=True, help="what finishing it pays")
    else:
        p.add_argument("id", type=int)
        p.add_argument("--title")
        p.add_argument("-p", "--points", type=float)
    p.add_argument("--due", help="ISO 8601, +2h, +3d, 'today 18:00', 'tomorrow 9:00' ('none' clears)")
    p.add_argument("--penalty", type=float, help="charged once if it goes overdue (default: half the points)")
    p.add_argument("--project", help="by name; made if new ('' for none)")
    p.add_argument("-t", "--tag", "-l", "--label", dest="tag", action="append",
                   help="a label (repeat for several; made if new). On edit, the full new set ('' clears)")
    p.add_argument("--repeat", help="daily, every:N, weekly:MO,WE,FR or monthly:15")
    p.add_argument("--notes")
    if full:
        p.add_argument("--section", help="a section of the project, by name; made if new ('' for none)")
        p.add_argument("--parent", type=int, help="make it a sub-task of this task id (0: top level)")
        p.add_argument("--priority", type=int, choices=[1, 2, 3, 4], help="1 highest, 4 none (the default)")
        p.add_argument("--scheduled", help="when you plan to do it (same forms as --due; 'none' clears)")
        p.add_argument("--duration", type=int, help="how long it takes, in minutes (0 clears)")
        p.add_argument("--effort", type=int, help="minutes of work it needs, your estimate (0 clears)")
        p.add_argument("--dread", type=int, choices=[0, 1, 2, 3, 4, 5], help="1 fine .. 5 dreading it (0 clears)")
        p.add_argument("--cue", help="when and where you'll do it ('' clears)")
        p.add_argument("--first-step", dest="first_step", help="the smallest next step ('' clears)")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bounty", description="Finish tasks to earn points; spend them in your apps.")
    p.add_argument("--json", action="store_true", help="print one JSON document")
    p.add_argument("--url", help=f"Bounty server (default: saved, $BOUNTY_URL or {DEFAULT_URL})")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="command")

    def cmd(name, fn, help_):
        c = sub.add_parser(name, help=help_, description=help_)
        c.set_defaults(fn=fn)
        return c

    def actions(c, name):
        s = c.add_subparsers(dest=name, required=True, metavar="action")

        def act(n, fn, help_):
            a = s.add_parser(n, help=help_, description=help_)
            a.set_defaults(fn=fn)
            return a
        return act

    c = cmd("serve", cmd_serve, "run the Bounty server")
    c.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to reach it over Tailscale")
    c.add_argument("--port", type=int, default=8777)
    c.add_argument("--data", help="data folder (default $BOUNTY_DATA or ~/.bounty)")
    c.add_argument("--calendar-port", type=int,
                   help="also serve the calendar feed, alone, on this port (e.g. 8778; default $BOUNTY_CALENDAR_PORT, else off)")
    cmd("setup", cmd_setup, "create the first account (the admin) on a new server").add_argument("name")
    cmd("login", cmd_login, "log in and save the session").add_argument("name")
    c = cmd("signup", cmd_signup, "create your own account on a server that allows it, and log in")
    c.add_argument("name")
    c.add_argument("--join", help="a join link (or its bty_join_ token), if the server is invite-only")
    cmd("logout", cmd_logout, "end this session")
    act = actions(cmd("account", None, "your account: name, closing it"), "action")
    act("show", cmd_account_show, "who you are, your partner and requests")
    act("rename", cmd_account_rename, "change your name (you log in with it)").add_argument("name")
    act("close", cmd_account_close, "close your account; your data is kept and the admin can reopen it")
    act("delete", cmd_account_delete, "delete your account, if it has no data of its own")
    act = actions(cmd("password", None, "change your password, or reset a forgotten one"), "action")
    act("change", cmd_password_change, "change your password (ends your other sign-ins)")
    act("link", cmd_password_link, "admin: a one-time link that lets a member set a new password").add_argument("name")
    act("reset", cmd_password_reset, "set a new password with a reset link, and log in").add_argument(
        "link", help="the link (or its bty_reset_ token)")
    c = cmd("recover", cmd_recover, "on the server: a password reset link for anyone (the admin too), from the database")
    c.add_argument("name")
    c.add_argument("--data", help="the server's data folder (default $BOUNTY_DATA or ~/.bounty)")
    act = actions(cmd("sessions", None, "where you're signed in"), "action")
    act("ls", cmd_sessions_ls, "list your sign-ins")
    act("end", cmd_sessions_end, "end one sign-in").add_argument("id", type=int)
    act("end-others", cmd_sessions_end_others, "sign out everywhere but here")
    add_task_args(cmd("add", cmd_add, "add a task"), new=True)
    add_task_args(cmd("edit", cmd_edit, "change an open task"), new=False)
    cmd("rm", cmd_rm, "delete a task (archived if it has history)").add_argument("id", type=int)
    c = cmd("ls", cmd_ls, "list open tasks")
    c.add_argument("--all", action="store_true", help="every status")
    c.add_argument("--status", choices=["open", "done", "approved", "rejected", "archived"])
    c.add_argument("--project", help="by name")
    c.add_argument("--inbox", action="store_true", help="only tasks with no project")
    c.add_argument("--tag", "--label", dest="tag")
    c.add_argument("--priority", type=int, choices=[1, 2, 3, 4])
    c.add_argument("--sort", choices=["due", "position", "priority"])
    c.add_argument("--search")
    c = cmd("move", cmd_move, "move a task to another project, section or parent, or reorder it (sub-tasks follow)")
    c.add_argument("id", type=int)
    c.add_argument("--project", help="by name (made if new)")
    c.add_argument("--inbox", action="store_true", help="out of any project (no project)")
    c.add_argument("--section", help="by name, in its project ('' for none)")
    c.add_argument("--parent", type=int, help="under this task")
    c.add_argument("--top", action="store_true", help="out from under its parent")
    c.add_argument("--index", type=int, help="its place among its siblings (0 = first)")
    act = actions(cmd("projects", None, "projects (nested), each member's own; a task may have none"), "action")
    act("ls", cmd_projects_ls, "list projects as a tree (* favorite)")\
        .add_argument("--archived", action="store_true", help="include archived ones")
    for n, fn, h in (("add", cmd_projects_add, "make a project"), ("edit", cmd_projects_edit, "change a project")):
        a = act(n, fn, h)
        a.add_argument("project", help="name" if n == "add" else "name or id")
        if n == "edit":
            a.add_argument("--name", help="rename it")
            a.add_argument("--archive", action=argparse.BooleanOptionalAction, default=None,
                           help="archive it (only once nothing in it is open), or --no-archive")
            a.add_argument("--position", type=int, help="its place among its siblings (0 = first)")
        a.add_argument("--parent", help="put it inside this project (name or id; 'none': top level)")
        a.add_argument("--color", help="red, orange, yellow, green, teal, blue, purple, pink, grey ('' none)")
        a.add_argument("--favorite", action=argparse.BooleanOptionalAction, default=None)
    act("rm", cmd_projects_rm, "delete a project: its tasks are left with no project").add_argument("project", help="name or id")
    act = actions(cmd("sections", None, "sections that split a project into groups"), "action")
    act("ls", cmd_sections_ls, "list sections").add_argument("--project", help="only this project's")
    a = act("add", cmd_sections_add, "add a section to a project")
    a.add_argument("project", help="name or id")
    a.add_argument("name")
    a = act("edit", cmd_sections_edit, "rename or reorder a section")
    a.add_argument("id", type=int)
    a.add_argument("--name")
    a.add_argument("--position", type=int, help="its place in the project (0 = first)")
    act("rm", cmd_sections_rm, "delete a section (its tasks stay in the project)").add_argument("id", type=int)
    act = actions(cmd("labels", None, "labels (tags), any number per task"), "action")
    act("ls", cmd_labels_ls, "list labels (* favorite)")
    for n, fn, h in (("add", cmd_labels_add, "make a label"), ("edit", cmd_labels_edit, "rename or change a label")):
        a = act(n, fn, h)
        a.add_argument("label", help="name" if n == "add" else "name or id")
        if n == "edit":
            a.add_argument("--name", help="rename it (on every task)")
            a.add_argument("--position", type=int, help="its place in the list (0 = first)")
        a.add_argument("--color")
        a.add_argument("--favorite", action=argparse.BooleanOptionalAction, default=None)
    act("rm", cmd_labels_rm, "delete a label (taken off every task)").add_argument("label", help="name or id")
    cmd("show", cmd_show, "show one task").add_argument("id", type=int)
    cmd("done", cmd_done, "check a task off and get its points").add_argument("id", type=int)
    cmd("undo", cmd_undo, "undo a check-off (its points are taken back)").add_argument("id", type=int)
    act = actions(cmd("offers", None, "tasks other people offer you; you accept or decline"), "action")
    act("ls", cmd_offers_ls, "offers to you, and the ones you sent")\
        .add_argument("--all", action="store_true", help="every status")
    a = act("send", cmd_offers_send, "offer a task to a member who added you (they see any penalty before accepting)")
    add_task_args(a, new=True, full=False)
    a.add_argument("--to", required=True, help="who it's for")
    a.add_argument("--shared", help="a shared project you're both in: give it to them there (no contact needed)")
    a.add_argument("--idem-key", help="makes a retried send count once")
    a = act("accept", cmd_offers_accept, "accept an offer: it becomes a task")
    a.add_argument("id", type=int)
    a.add_argument("-p", "--points", type=float, help="change the points")
    a.add_argument("--penalty", type=float, help="change the penalty")
    a.add_argument("--due", help="change the due time")
    a = act("decline", cmd_offers_decline, "decline an offer")
    a.add_argument("id", type=int)
    a.add_argument("--note")
    act("withdraw", cmd_offers_withdraw, "take back an offer you sent").add_argument("id", type=int)
    act = actions(cmd("invites", None, "links that let anyone offer you tasks"), "action")
    act("ls", cmd_invites_ls, "list invite links")
    act("add", cmd_invites_add, "make a link to share").add_argument("label", help="who it's for")
    act("revoke", cmd_invites_revoke, "turn a link off").add_argument("id", type=int)
    act = actions(cmd("inbox", None, "capture a thought now, set its points later"), "action")
    a = act("add", cmd_inbox_add, "capture a line (no points needed)")
    a.add_argument("text", nargs="+")
    a.add_argument("--idem-key", help="makes a retried capture count once")
    a.add_argument("--literal", action="store_true", help="don't read points, times or tags from the line")
    act("sync", cmd_inbox_sync, "send captures saved while Bounty was unreachable")
    act("ls", cmd_inbox_ls, "what's waiting to be filed")
    a = act("file", cmd_inbox_file, "turn an inbox item into a task")
    add_task_args(a, new=False)
    a.set_defaults(points=None)
    act("rm", cmd_inbox_rm, "discard an inbox item").add_argument("id", type=int)
    cmd("parse", cmd_parse, "show how a one-line task would be read (changes nothing)")\
        .add_argument("text", nargs="+")
    cmd("balance", cmd_balance, "show your points")
    cmd("summary", cmd_summary, "points, what's due today and what needs you, in one line")
    a = cmd("sync", cmd_sync, "your open tasks and summary, or only what changed since an earlier sync (for scripts)")
    a.add_argument("--since", help="the token of an earlier sync: only tasks that changed after it")
    a.add_argument("--structure", help="its structureTag: leaves out projects and labels if they're the same")
    cmd("history", cmd_history, "show point movements").add_argument("--limit", type=int, default=30)
    c = cmd("adjust", cmd_adjust, "correct your own points (+ or -), with a note")
    c.add_argument("points", type=float)
    c.add_argument("note")
    act = actions(cmd("apps", None, "paired apps that spend your points"), "action")
    act("ls", cmd_apps_ls, "list paired apps and pairing requests")
    act("approve", cmd_apps_approve, "approve an app's pairing code").add_argument("code")
    act("deny", cmd_apps_deny, "decline an app's pairing code").add_argument("code")
    act("revoke", cmd_apps_revoke, "stop an app from spending").add_argument("id", type=int)
    cmd("streaks", cmd_streaks, "how well each repeating task is going")\
        .add_argument("--all", action="store_true", help="include repeats that have ended")
    act = actions(cmd("members", None, "the people on this Bounty, each with their own wallet"), "action")
    act("ls", cmd_members_ls, "list members, who you added and who you can offer tasks to")
    act("add", cmd_members_add, "admin: create a member's account").add_argument("name")
    act("rm", cmd_members_rm, "admin: remove a member who has no data of their own").add_argument("name")
    act("close", cmd_members_close, "admin: close a member's account (data kept, can't sign in)").add_argument("name")
    act("reopen", cmd_members_reopen, "admin: reopen a closed account").add_argument("name")
    act("hand-over", cmd_members_hand_over, "admin: make another member the admin").add_argument("name")
    act = actions(cmd("partner", None, "your accountability partner: hears when you miss a task (not #private ones)"),
                  "action")
    act("show", cmd_partner_show, "your partner, and whose partner you are")
    act("set", cmd_partner_set, "ask another member to be your partner (your old one is told)").add_argument("name")
    act("accept", cmd_partner_accept, "agree to be someone's partner").add_argument("name")
    act("decline", cmd_partner_decline, "say no to being someone's partner").add_argument("name")
    act("leave", cmd_partner_leave, "stop being someone's partner (they're told)").add_argument("name")
    act("clear", cmd_partner_clear, "have no partner (they're told)")
    act("add", cmd_partner_add, "admin: create a member's account and make them your partner").add_argument("name")
    a = act("failures", cmd_partner_failures, "as someone's partner: the tasks they missed, the ones you gave first")
    a.add_argument("--limit", type=int, default=50)
    a.add_argument("--keep-new", action="store_true", help="don't mark them seen")
    cmd("failures", cmd_failures, "the tasks you missed: what your partner sees (minus private ones)")\
        .add_argument("--limit", type=int, default=50)
    act = actions(cmd("contacts", None, "members you added: they (and your partner) can offer you tasks"), "action")
    act("ls", cmd_contacts_ls, "who can offer you tasks")
    act("add", cmd_contacts_add, "let a member offer you tasks").add_argument("name")
    act("rm", cmd_contacts_rm, "stop a member offering you tasks").add_argument("name")
    act = actions(cmd("blocks", None, "members you blocked: no ties of any kind between you"), "action")
    act("ls", cmd_blocks_ls, "who you blocked")
    act("add", cmd_blocks_add, "block a member (they aren't told)").add_argument("name")
    act("rm", cmd_blocks_rm, "unblock a member").add_argument("name")
    act = actions(cmd("join", None, "join links: let someone create their own account"), "action")
    act("ls", cmd_join_ls, "list your join links (the admin: everyone's)")
    act("add", cmd_join_add, "make a single-use link, good for 7 days").add_argument("label", nargs="?",
                                                                                    help="who it's for")
    act("revoke", cmd_join_revoke, "turn a link off").add_argument("id", type=int)
    act = actions(cmd("settings", None, "your settings (timezone, reminders, ntfy topic) and the server's"), "action")
    act("get", cmd_settings_get, "show settings")
    a = act("set", cmd_settings_set, "change a setting ('' clears it); server-wide ones are the admin's")
    a.add_argument("key", choices=["timezone", "reminderMinutes", "ntfyTopic", "ntfyServer", "ntfyToken", "publicUrl",
                                   "vapidSubject", "calendarUrl", "signup", "memberList", "ntfyOwnerTopic"])
    a.add_argument("value")
    act = actions(cmd("notify", None, "notifications"), "action")
    act("ls", cmd_notify_ls, "your latest notifications, newest first").add_argument(
        "--since", type=int, default=0, help="only those after this id")
    act("test", cmd_notify_test, "send yourself a test notification")
    c = cmd("export", cmd_export, "download everything (json) or your tasks (csv)")
    c.add_argument("--format", choices=["json", "csv"], default="json")
    c.add_argument("-o", "--output", help="write to this file (default: stdout)")
    c = cmd("import", cmd_import, "import a Todoist CSV or a Bounty JSON export (re-importing adds nothing twice)")
    c.add_argument("file")
    c.add_argument("-p", "--points", type=float, help="points for tasks that don't say (otherwise they go to the inbox)")
    c.add_argument("--penalty", type=float, help="penalty for imported Todoist tasks (default 0)")
    c.add_argument("--project", help="project for Todoist tasks (default: the file's name)")
    c.add_argument("--format", choices=["auto", "todoist", "bounty"], default="auto")
    c.add_argument("--dry-run", action="store_true", help="show what would happen; change nothing")
    c.add_argument("-v", "--verbose", action="store_true", help="list every row")
    act = actions(cmd("templates", None, "named sets of tasks to create again"), "action")
    act("ls", cmd_templates_ls, "list templates")
    a = act("save", cmd_templates_save, "save open tasks as a template (due times kept relative to now)")
    a.add_argument("name")
    a.add_argument("--project", help="every open task in this project")
    a.add_argument("--task", type=int, action="append", help="a task id (repeat it)")
    a.add_argument("--replace", action="store_true", help="overwrite a template with this name")
    a = act("apply", cmd_templates_apply, "create a template's tasks, due relative to now")
    a.add_argument("ref", help="template name or id")
    a.add_argument("--project", help="put the tasks in this project instead")
    a.add_argument("--idem-key", help="makes a retried apply count once")
    act("rm", cmd_templates_rm, "delete a template").add_argument("ref", help="template name or id")
    a = act("share", cmd_templates_share, "give a member a copy (someone who added you, or shares a project with you)")
    a.add_argument("ref", help="template name or id")
    a.add_argument("--to", required=True, help="the member")
    act = actions(cmd("backup", None, "database backups (one a day, the newest 14 kept)"), "action")
    act("now", cmd_backup_now, "make a backup now")
    act("ls", cmd_backup_ls, "list backups")
    act("mine", cmd_backup_mine, "the backups you can get your own data back from")
    c = act("restore", cmd_backup_restore, "bring back your own open tasks and inbox items from a backup")
    c.add_argument("name", help="a backup's name, from `bounty backup mine`")
    c.add_argument("--dry-run", action="store_true", help="only show what would come back")
    c.add_argument("-o", "--output", help="also save that backup's export of your data to this file")
    act = actions(cmd("calendar", None, "a calendar feed (ICS URL) of your open tasks"), "action")
    act("ls", cmd_calendar_ls, "list feed links")
    act("add", cmd_calendar_add, "make a feed link (shown once)")\
        .add_argument("--privacy", choices=["busy", "title", "full"], default="title", help="what events show")
    a = act("set", cmd_calendar_set, "change what a feed shows")
    a.add_argument("id", type=int)
    a.add_argument("--privacy", choices=["busy", "title", "full"], required=True)
    act("regenerate", cmd_calendar_regenerate, "replace a feed's link (the old one stops working)").add_argument("id", type=int)
    act("revoke", cmd_calendar_revoke, "turn a feed link off").add_argument("id", type=int)
    add_ai_commands(cmd, actions)
    from . import cli_extras  # comment, attach, activity (it imports this module)
    cli_extras.add_commands(cmd, actions)
    from .remind_cli import add_remind_commands
    add_remind_commands(cmd, actions)
    from .insights_cli import add_insights_commands  # insights, goals, daysoff
    add_insights_commands(cmd, actions)
    from .filter_cli import add_filter_commands  # filter, search, bulk, layout
    add_filter_commands(cmd, actions)
    from .together_cli import add_together_commands  # share, board, focus, postponed
    add_together_commands(cmd, actions)
    from .recovery_cli import add_recovery_commands  # replan, recovery settings, and the rest of pressure and recovery
    add_recovery_commands(cmd, actions)
    from .guide_cli import add_guide_commands  # guide: the walk-through
    add_guide_commands(cmd, actions)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        args.fn(args)
    except CliError as e:
        if args.json:
            print(json.dumps({"error": str(e), "code": e.code}))
        else:
            print(f"bounty: {e}", file=sys.stderr)
        return e.code
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
