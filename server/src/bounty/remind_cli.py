"""`bounty remind`: a task's reminders from the command line (add, list, edit, rm, snooze). Mounted by cli.parser()."""

import argparse
import re
import uuid

from .cli import CliError, api, fmt_due, out, parse_due


def parse_minutes(s: str) -> int:
    """'30m', '2h', '1d', '1h30m' or a bare number of minutes."""
    raw = s.strip().lower()
    if raw.isdigit():
        return int(raw)
    parts = re.fullmatch(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m(?:in)?)?", raw)
    if not raw or not parts or not any(parts.groups()):
        raise CliError(f"Can't read the duration {s!r}. Use 30m, 2h, 1d or 1h30m.")
    d, h, m = (int(x or 0) for x in parts.groups())
    return d * 1440 + h * 60 + m


def fmt_minutes(n: int) -> str:
    if n and n % 1440 == 0:
        return f"{n // 1440} d"
    if n and n % 60 == 0:
        return f"{n // 60} h"
    return f"{n} min"


def fmt_reminder(r: dict) -> str:
    if r["kind"] == "absolute":
        what = f"at {fmt_due(r['at'])}" + (f", every {fmt_minutes(r['repeatMin'])}" if r["repeatMin"] else "")
    elif r["kind"] == "relative":
        what = f"{fmt_minutes(r['offsetMin'])} before {r['anchor']}"
    else:
        place = r["placeName"] or f"{r['lat']:.5f},{r['lng']:.5f}"
        what = f"on {'arriving at' if r['trigger'] == 'arrive' else 'leaving'} {place} ({r['radiusM']} m; Android only)"
    task = f"  [{r['task']['title']}]" if r.get("task") else ""
    nxt = f"  next {fmt_due(r['nextFireAt'])}" if r["nextFireAt"] else ""
    return f"#{r['id']:<4} task #{r['taskId']}: {what}{nxt}{task}"


def cmd_remind_add(args):
    if sum(x is not None for x in (args.at, args.before, args.lat)) != 1:
        raise CliError("Say when: --at TIME, --before 30m, or a place with --lat and --lng.")
    if args.at is not None:
        body = {"kind": "absolute", "at": parse_due(args.at)}
        if args.every:
            body["repeatMin"] = parse_minutes(args.every)
    elif args.before is not None:
        body = {"kind": "relative", "offsetMin": parse_minutes(args.before), "anchor": args.anchor}
    else:
        if args.lng is None:
            raise CliError("A place needs both --lat and --lng.")
        body = {"kind": "location", "lat": args.lat, "lng": args.lng, "radiusM": args.radius,
                "trigger": "leave" if args.leave else "arrive", "placeName": args.place or ""}
    body["idem_key"] = args.idem_key or str(uuid.uuid4())
    r = api(args)("POST", f"/api/tasks/{args.task}/reminders", json=body)
    out(args, r, "Added " + fmt_reminder(r))


def cmd_remind_list(args):
    a = api(args)
    if args.task is not None:
        rs = a("GET", f"/api/tasks/{args.task}/reminders")
        if args.kind:
            rs = [r for r in rs if r["kind"] == args.kind]
    else:
        rs = a("GET", "/api/reminders", params={k: v for k, v in (("kind", args.kind), ("all", args.all and "true")) if v})
    out(args, rs, "\n".join(fmt_reminder(r) for r in rs) or "No reminders.")


def cmd_remind_edit(args):
    body = {}
    if args.at is not None:
        body["at"] = parse_due(args.at)
    if args.every is not None:
        body["repeatMin"] = parse_minutes(args.every) if args.every not in ("", "never") else None
    if args.before is not None:
        body["offsetMin"] = parse_minutes(args.before)
    if args.anchor is not None:
        body["anchor"] = args.anchor
    for flag, key in (("lat", "lat"), ("lng", "lng"), ("radius", "radiusM"), ("place", "placeName")):
        if getattr(args, flag) is not None:
            body[key] = getattr(args, flag)
    if args.leave is not None:
        body["trigger"] = "leave" if args.leave else "arrive"
    if not body:
        raise CliError("Nothing to change: give --at, --every, --before, --anchor or a place's fields.")
    r = api(args)("PATCH", f"/api/reminders/{args.id}", json=body)
    out(args, r, "Changed " + fmt_reminder(r))


def cmd_remind_rm(args):
    r = api(args)("DELETE", f"/api/reminders/{args.id}")
    out(args, r, f"Removed reminder #{args.id}.")


def cmd_remind_snooze(args):
    r = api(args)("POST", f"/api/reminders/{args.id}/snooze", json={"minutes": parse_minutes(args.for_)})
    out(args, r, f"Snoozed until {fmt_due(r['snoozedUntil'])}.")


def add_remind_commands(cmd, actions) -> None:
    act = actions(cmd("remind", None, "a task's reminders: at a time, before it's due, or at a place (Android)"),
                  "action")
    a = act("add", cmd_remind_add, "add a reminder to one of your tasks")
    a.add_argument("task", type=int)
    a.add_argument("--at", help="a time: ISO 8601, +2h, 'tomorrow 9:00'")
    a.add_argument("--every", help="with --at: again every 30m, 1h ... until the task is done")
    a.add_argument("--before", help="this long before the task's time: 30m, 2h, 1d")
    a.add_argument("--anchor", choices=["due", "scheduled"], default="due", help="with --before: which time")
    a.add_argument("--place", help="a place's name (with --lat and --lng)")
    a.add_argument("--lat", type=float)
    a.add_argument("--lng", type=float)
    a.add_argument("--radius", type=int, default=150, help="metres (default 150)")
    a.add_argument("--leave", action="store_true", help="fire on leaving the place, not arriving")
    a.add_argument("--idem-key", help="makes a retried add count once")
    a = act("list", cmd_remind_list, "your upcoming reminders, or one task's")
    a.add_argument("task", type=int, nargs="?")
    a.add_argument("--kind", choices=["absolute", "relative", "location"])
    a.add_argument("--all", action="store_true", help="include reminders of finished tasks")
    a = act("edit", cmd_remind_edit, "change a reminder (its kind stays; it fires again if its time is still ahead)")
    a.add_argument("id", type=int)
    a.add_argument("--at", help="a time reminder's new time")
    a.add_argument("--every", help="repeat every 30m, 1h ... ('never' stops repeating)")
    a.add_argument("--before", help="a relative reminder's new offset: 30m, 2h, 1d")
    a.add_argument("--anchor", choices=["due", "scheduled"])
    a.add_argument("--place")
    a.add_argument("--lat", type=float)
    a.add_argument("--lng", type=float)
    a.add_argument("--radius", type=int)
    a.add_argument("--leave", action=argparse.BooleanOptionalAction, default=None,
                   help="fire on leaving (--no-leave: on arriving)")
    act("rm", cmd_remind_rm, "delete a reminder").add_argument("id", type=int)
    a = act("snooze", cmd_remind_snooze, "fire a reminder again later")
    a.add_argument("id", type=int)
    a.add_argument("--for", dest="for_", default="10m", help="how long: 10m (default), 1h ...")
