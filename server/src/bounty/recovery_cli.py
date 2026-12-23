"""`bounty replan`, `bounty recovery` and the other pressure-and-recovery commands (docs/pressure-and-recovery-spec.md).

Registered by cli.parser() with one call (`add_recovery_commands`). Same conventions as cli.py: --json prints one
document.
"""

import json

from .cli import CliError, api, fmt_due, fmt_task, out, parse_due


def _value(key: str, raw: str):
    """A setting's value from the command line: on/off (true/false), a number, null (the default), or text."""
    low = raw.strip().lower()
    if key == "weeklyReviewDay":
        return low or None
    if low in ("true", "on", "yes"):
        return True
    if low in ("false", "off", "no"):
        return False
    if low in ("null", "none", "default", ""):
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def cmd_recovery_show(args):
    s = api(args)("GET", "/api/allowance/settings")
    out(args, s, "\n".join(f"{k:20} {json.dumps(v)}" for k, v in s.items() if k != "canSetRescue"))


def cmd_recovery_set(args):
    v = _value(args.key, args.value)
    s = api(args)("PUT", "/api/allowance/settings", json={args.key: v})
    out(args, s, f"{args.key} = {json.dumps(s[args.key])}")


def cmd_recovery_preset(args):
    if args.name:
        r = api(args)("PUT", "/api/allowance/presets", json={"name": args.name})
    else:
        r = api(args)("GET", "/api/allowance/presets")
    lines = [f"{'*' if p['name'] == r['current'] else ' '} {p['name']:9} {p['text']}" for p in r["presets"]]
    if not r["current"]:
        lines.append("  (your settings match none of them: some were set by hand)")
    out(args, r, "\n".join(lines))


def cmd_replan(args):
    a = api(args)
    if not (args.to or args.due or args.first_step is not None or args.cue is not None):
        r = a("GET", f"/api/tasks/{args.id}/replan")
        lines = [fmt_task(r["task"])]
        if r["rescue"]:
            lines.append(f"Re-plan before {fmt_due(r['rescueUntil'])} and there's no penalty.")
        lines += [f"  --to {m['key']:9} {m['label']}, {fmt_due(m['at'])}" for m in r["landmarks"]]
        out(args, r, "\n".join(lines))
        return
    body: dict = {}
    if args.to:
        body["landmark"] = args.to
    elif args.due:
        body["due"] = parse_due(args.due)
    if args.first_step is not None:
        body["firstStep"] = args.first_step
    if args.cue is not None:
        body["cue"] = args.cue
    r = a("POST", f"/api/tasks/{args.id}/replan", json=body)
    out(args, r, fmt_task(r["task"]))


def cmd_comeback_show(args):
    r = api(args)("GET", "/api/comeback")
    if not r["show"]:
        text = f"Last active {fmt_due(r['lastActive']) if r['lastActive'] else 'never'}; {r['open']} open, {r['overdue']} overdue."
    else:
        text = f"Welcome back. {r['daysAway']} days away; {r['open']} open, {r['overdue']} overdue."
    if r["suggestion"]:
        text += f"\n{r['suggestion']['text']}  (#{r['suggestion']['task']['id']})"
    if r["overdue"]:
        text += f"\nbounty comeback fresh-start  moves the {r['overdue']} overdue to {r['freshStart']['label'].lower()}"
    out(args, r, text)


def _moved_text(m: dict) -> str:
    text = f"{m['moved']} moved"
    if m["failed"]:
        text += f", {m['failed']} couldn't move"
    return text + (f" (to {fmt_due(m['to'])})." if m.get("to") else ".")


def cmd_comeback_fresh(args):
    r = api(args)("POST", "/api/comeback/fresh-start", json={"idem_key": args.idem_key} if args.idem_key else {})
    out(args, r, _moved_text(r))


def cmd_week_show(args):
    r = api(args)("GET", "/api/week/plan")
    focus = set((r["focus"] or {}).get("taskIds", []))
    lines = [f"Week of {r['week']}: pick up to {r['maxFocus']} (bounty week plan ID ...)."]
    lines += [("* " if t["id"] in focus else "  ") + fmt_task(t) for t in r["candidates"][:15]]
    if r["overdue"]:
        lines.append(f"{r['overdue']} overdue: --move-overdue monday gives them a fresh start.")
    out(args, r, "\n".join(lines))


def cmd_week_plan(args):
    cues = {}
    for c in args.cue or []:
        k, _, v = c.partition("=")
        if not k.strip().isdigit():
            raise CliError("--cue is ID=text, e.g. --cue 12='after lunch'")
        cues[k.strip()] = v
    body = {"taskIds": args.ids, "cues": cues}
    if args.move_overdue:
        body["moveOverdueTo"] = args.move_overdue
    r = api(args)("POST", "/api/week/plan", json=body)
    text = f"This week: {', '.join('#' + str(i) for i in r['focus']['taskIds']) or 'nothing picked'}."
    if r["moved"]:
        text += " " + _moved_text(r["moved"])
    out(args, r, text)


def fmt_session(w: dict | None) -> str:
    if not w:
        return "No session running."
    if w["running"]:
        left = max(0, w["plannedMin"] * 60 - w["elapsedSec"])
        return f"Working on #{w['taskId']} {w['title'] or ''}: {left // 60}:{left % 60:02d} left of {w['plannedMin']} min (session {w['id']})."
    return f"Session {w['id']} on #{w['taskId']} {w['title'] or ''}: {w['minutes']} min, {w['outcome']}."


def cmd_start(args):
    body = {"minutes": args.minutes}
    if args.together or args.invite:
        body.update(together=True, invite=args.invite or [])
    r = api(args)("POST", f"/api/tasks/{args.id}/start", json=body)
    out(args, r, ("Already running. " if r.get("alreadyRunning") else "Started. Stopping early is fine. ") + fmt_session(r))


def cmd_stop(args):
    a = api(args)
    w = a("GET", "/api/work/current")
    if not w:
        raise CliError("No session is running.")
    r = a("POST", f"/api/work/{w['id']}/stop", json={"outcome": args.outcome} if args.outcome else {})
    text = fmt_session(r) + (f" {r['reliefMin']} min back on today's allowance." if r.get("reliefMin") else "")
    out(args, r, text)


def cmd_work(args):
    a = api(args)
    if args.history:
        r = a("GET", "/api/work")
        out(args, r, "\n".join(fmt_session(w) for w in r) or "No sessions yet.")
    else:
        r = a("GET", "/api/work/current")
        out(args, r, fmt_session(r))


SIGNALS = {"snoozes": "snoozed or postponed 3+ times in 2 weeks", "dread": "dreaded and untouched for a week",
           "slipped": "the last two rounds went overdue"}


def cmd_avoidance_ls(args):
    r = api(args)("GET", "/api/avoidance")
    lines = [f"#{c['task']['id']} {c['task']['title']}: {', '.join(SIGNALS[s] for s in c['signals'])}."
             f" Help: {', '.join(c['offers'])}" for c in r]
    out(args, r, "\n".join(lines) or "Nothing keeps slipping.")


def cmd_avoidance_hide(args):
    r = api(args)("POST", f"/api/avoidance/{args.id}/dismiss")
    out(args, r, f"Hidden until {fmt_due(r['hiddenUntil'])}.")


def cmd_stuck_on(args):
    r = api(args)("POST", f"/api/tasks/{args.id}/stuck", json={"note": args.note or ""})
    out(args, r, "Your accountability partner knows. Not late, just stuck. `bounty stuck resolve` when you're moving again.")


def cmd_stuck_ls(args):
    r = api(args)("GET", "/api/stuck", params={"all": "true"} if args.all else None)
    out(args, r, "\n".join(f"#{s['id']} stuck on #{s['taskId']} {s['title']}"
                           + (f": {s['note']}" if s["note"] else "") + (" (resolved)" if s["resolvedAt"] else "")
                           for s in r) or "Not stuck on anything.")


def cmd_stuck_resolve(args):
    r = api(args)("POST", f"/api/stuck/{args.id}/resolve")
    out(args, r, f"Resolved #{r['id']}.")


def _bar(st: dict) -> str:
    total = st["budgetMin"] + st["bonusMin"]
    text = f"{st['remainingMin']} min left today of {total} ({st['budgetMin']} + {st['bonusMin']} given back), {st['usedMin']} used."
    if not st["enabled"]:
        text += "\nThe allowance is off: apps use points only. Turn it on with: bounty recovery set allowanceMode on"
    if st["pausedUntil"]:
        text += f"\nPaused until {st['pausedUntil']}: the full allowance."
    return text


def _why(st: dict) -> str:
    if not st["binding"]:
        return "Nothing pressing: the full allowance."
    lead = "Overdue work" if st["bindingOverdue"] else f"Due by {fmt_due(st['bindingDeadline'])}"
    lines = [f"{lead}: about {st['demandMin']} min of work, {st['capacityMin']} min of focus time to do it in "
             f"(load {st['load']:.0%})."]
    lines += [f"  #{i['taskId']:<5} {i['minutes']:>4} min  {i['title']}" for i in st["binding"]]
    return "\n".join(lines)


def cmd_allowance_show(args):
    st = api(args)("GET", "/api/allowance")
    out(args, st, _bar(st) + f"\nBand: {st['band']}. " + _why(st).split("\n")[0])


def cmd_allowance_explain(args):
    st = api(args)("GET", "/api/allowance")
    fc = "\n".join(f"  in {f['inDays']:>2} days: {f['allowanceMin']} min" + (f"  ({f['because']['title']})" if f["because"] else "")
                   for f in st["forecast"])
    out(args, st, f"{_bar(st)}\n\nWhy: {_why(st)}\n\nIf nothing gets done:\n{fc}\n\n"
                  f"What gives time back: a work session (bounty start ID) gives up to {st['reliefCapMin']} min a day.")


def cmd_allowance_usage(args):
    rows = api(args)("GET", "/api/allowance/usage", params={"day": args.day} if args.day else None)
    out(args, rows, "\n".join(f"{r['at'][:16]}  {r['seconds'] // 60:>4} min  {(r['app'] or {}).get('name', '?')}: {r['item']}"
                               + ("  (free)" if r["free"] else "") for r in rows) or "No usage reported.")


def cmd_pause(args):
    a = api(args)
    if args.end:
        r = a("DELETE", "/api/pause")
        out(args, r, f"Ended {r['ended']} pause{'s' if r['ended'] != 1 else ''}.")
    elif args.days is None:
        r = a("GET", "/api/pause")
        out(args, r, "\n".join(f"{p['first']} to {p['last']}  {p['note']}" for p in r) or "No pauses.")
    else:
        r = a("POST", "/api/pause", json={"days": args.days, "note": args.note or ""})
        out(args, r, f"Paused until {r['last']}. The full allowance; penalties and points are unchanged.")


def _fmt_bundle(b: dict) -> str:
    return f"#{b['id']:<4} {b['app']['name']}: {b['item'] or 'anything'}"


def cmd_bundle_ls(args):
    rows = api(args)("GET", f"/api/tasks/{args.task}/bundles")
    out(args, rows, "\n".join(map(_fmt_bundle, rows)) or "No bundles on this task.")


def cmd_bundle_add(args):
    a = api(args)
    apps = [x for x in a("GET", "/api/apps") if not x["revoked"]]
    match = [x for x in apps if str(x["id"]) == args.app or x["name"].lower() == args.app.lower()]
    if not match:
        raise CliError(f"No paired app {args.app!r}. `bounty apps ls` lists them.")
    b = a("POST", f"/api/tasks/{args.task}/bundles", json={"appId": match[0]["id"], "item": args.item or ""})
    out(args, b, f"While you work on #{args.task}, {b['app']['name']}: {b['item'] or 'anything'} is free. ({_fmt_bundle(b)})")


def cmd_bundle_rm(args):
    r = api(args)("DELETE", f"/api/bundles/{args.id}")
    out(args, r, f"Removed bundle #{args.id}.")


def add_recovery_commands(cmd, actions) -> None:
    act = actions(cmd("bundle", None, "temptation bundles: an app's item is free while you work on a task"), "action")
    act("ls", cmd_bundle_ls, "a task's bundles").add_argument("task", type=int)
    a = act("add", cmd_bundle_add, "bundle an app (and an item it names) with a task")
    a.add_argument("task", type=int)
    a.add_argument("--app", required=True, help="a paired app's name or id")
    a.add_argument("--item", help="the app's own name for it (default: anything in the app)")
    act("rm", cmd_bundle_rm, "remove a bundle").add_argument("id", type=int)
    act = actions(cmd("allowance", None, "today's app time, set by how tight your deadlines are"), "action")
    act("show", cmd_allowance_show, "minutes left today")
    act("explain", cmd_allowance_explain, "why: the deadline that binds, its tasks, and the forecast")
    act("usage", cmd_allowance_usage, "what apps reported").add_argument("--day", help="YYYY-MM-DD")
    c = cmd("pause", cmd_pause, "a hard week: the full allowance for up to 14 days in any 30 (without options: list)")
    c.add_argument("--days", type=int, help="from today, 1 to 14")
    c.add_argument("--note")
    c.add_argument("--end", action="store_true", help="end the pause going on now")
    act = actions(cmd("avoidance", None, "tasks that keep slipping, and the help on offer"), "action")
    act("ls", cmd_avoidance_ls, "list them")
    act("hide", cmd_avoidance_hide, "hide a task's card for 7 days").add_argument("id", type=int)
    act = actions(cmd("stuck", None, "tell your accountability partner you're stuck on a task (no penalty, nothing changes)"), "action")
    a = act("on", cmd_stuck_on, "say you're stuck on a task")
    a.add_argument("id", type=int)
    a.add_argument("--note")
    act("ls", cmd_stuck_ls, "your stuck signals")\
        .add_argument("--all", action="store_true", help="resolved ones too")
    act("resolve", cmd_stuck_resolve, "mark one answered").add_argument("id", type=int)
    c = cmd("start", cmd_start, "start a short work session on a task (stopping early is fine)")
    c.add_argument("id", type=int)
    c.add_argument("--minutes", type=int, choices=[5, 15, 25], default=5)
    c.add_argument("--together", action="store_true", help="people you know may see it and join (`bounty focus`)")
    c.add_argument("--invite", action="append", help="tell this member (repeat it); implies --together")
    cmd("stop", cmd_stop, "end the running work session").add_argument("--outcome", choices=["done", "stopped"])
    cmd("work", cmd_work, "the running work session").add_argument("--history", action="store_true", help="recent sessions")
    act = actions(cmd("comeback", None, "the welcome-back screen after time away, and its fresh start"), "action")
    act("show", cmd_comeback_show, "what welcome-back would show")
    act("fresh-start", cmd_comeback_fresh, "move every overdue task to tomorrow morning")\
        .add_argument("--idem-key", help="makes a retry count once")
    act = actions(cmd("week", None, "the weekly fresh start: up to three things for the week"), "action")
    act("show", cmd_week_show, "candidates and this week's picks")
    a = act("plan", cmd_week_plan, "pick up to three tasks, give them cues, move the overdue ones")
    a.add_argument("ids", type=int, nargs="*")
    a.add_argument("--cue", action="append", help="ID=when and where (repeat it)")
    a.add_argument("--move-overdue", help="a landmark (tomorrow, weekend, monday, month) or a time")
    act = actions(cmd("recovery", None, "pressure and recovery settings: soft notices, the rescue window, the "
                                        "welcome-back screen, the allowance"), "action")
    act("show", cmd_recovery_show, "show the settings")
    a = act("set", cmd_recovery_set, "change one (null resets it)")
    a.add_argument("key")
    a.add_argument("value")
    act("preset", cmd_recovery_preset, "gentle, standard or firm: how hard a slip lands (without a name: list them)")\
        .add_argument("name", nargs="?", choices=["gentle", "standard", "firm"])
    c = cmd("replan", cmd_replan, "give a task a fresh start: a new time, the smallest next step, a cue "
                                  "(without options: show the choices)")
    c.add_argument("id", type=int)
    c.add_argument("--to", help="a landmark: evening, tomorrow, weekend, monday, month")
    c.add_argument("--due", help="or an exact time (same forms as bounty add --due)")
    c.add_argument("--first-step", dest="first_step", help="the smallest next step")
    c.add_argument("--cue", help="when and where you'll do it")


__all__ = ["add_recovery_commands", "CliError"]
