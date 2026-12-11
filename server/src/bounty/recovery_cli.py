"""`bounty replan`, `bounty recovery` and the other pressure-and-recovery commands (docs/pressure-and-recovery-spec.md).

Registered by cli.parser() with one call (`add_recovery_commands`). Same conventions as cli.py: --json prints one
document, and a reviewer's --member reads a member's data (and sets their rescueHours).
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


def cmd_replan(args):
    a = api(args)
    if not (args.to or args.due or args.first_step is not None or args.cue is not None):
        r = a("GET", f"/api/tasks/{args.id}/replan")
        lines = [fmt_task(r["task"])]
        if r["rescue"]:
            lines.append(f"Re-plan before {fmt_due(r['rescueUntil'])} and there's no penalty.")
        elif r["needsReviewer"]:
            lines.append("A later time goes to your reviewer to approve.")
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
    text = fmt_task(r["task"])
    if r["change"]:
        text += f"\nThe new time waits for your reviewer: {r['change']['summary']} (change request #{r['change']['id']})"
    out(args, r, text)


def add_recovery_commands(cmd, actions) -> None:
    act = actions(cmd("recovery", None, "pressure and recovery settings: soft notices, the rescue window, the "
                                        "welcome-back screen, the allowance"), "action")
    act("show", cmd_recovery_show, "show the settings")
    a = act("set", cmd_recovery_set, "change one (null resets it); a reviewer sets a member's rescueHours with --member")
    a.add_argument("key")
    a.add_argument("value")
    c = cmd("replan", cmd_replan, "give a task a fresh start: a new time, the smallest next step, a cue "
                                  "(without options: show the choices)")
    c.add_argument("id", type=int)
    c.add_argument("--to", help="a landmark: evening, tomorrow, weekend, monday, month")
    c.add_argument("--due", help="or an exact time (same forms as bounty add --due)")
    c.add_argument("--first-step", dest="first_step", help="the smallest next step")
    c.add_argument("--cue", help="when and where you'll do it")


__all__ = ["add_recovery_commands", "CliError"]
