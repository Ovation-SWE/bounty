"""`bounty insights`, `bounty goals` and `bounty daysoff`: insights, goals and days off from the command line.

Registered by cli.parser() with one call (`add_insights_commands`). Same conventions as cli.py: --json prints one
document, and a reviewer's --member reads a member's insights and goals (only your own can be changed).
"""

from .cli import CliError, api, find_project, fmt_pts, out

BARS = " ▁▂▃▄▅▆▇█"


def spark(values: list[float]) -> str:
    top = max(values, default=0)
    return "".join(BARS[round(v / top * (len(BARS) - 1)) if top > 0 else 0] for v in values)


def fmt_goals(g: dict) -> str:
    d, w, s = g["daily"], g["weekly"], g["settings"]
    lines = []
    if d["goal"]:
        lines.append(f"Today      {d['done']}/{d['goal']}" + (" (met)" if d["met"] else "") + (" (day off)" if d["dayOff"] else "")
                     + f"   streak {d['current']} day{'' if d['current'] == 1 else 's'}, longest {d['longest']}")
    else:
        lines.append("Daily goal off")
    if w["goal"]:
        lines.append(f"This week  {w['done']}/{w['goal']}" + (" (met)" if w["met"] else "")
                     + f"   streak {w['current']} week{'' if w['current'] == 1 else 's'}, longest {w['longest']}")
    else:
        lines.append("Weekly goal off")
    lines.append("Days off   " + (" ".join(s["daysOff"]) or "none") + ("   on vacation" if s["onVacation"] else ""))
    lines += [f"Vacation   #{v['id']} {v['start']} to {v['end'] or '(until ended)'}" + (f"  {v['note']}" if v["note"] else "")
              for v in s["vacations"]]
    lines.append("Notify     " + ("on" if s["notify"] else "off") + " when the daily goal is reached")
    return "\n".join(lines)


def fmt_insights(r: dict) -> str:
    t = r["totals"]
    days = r["daily"]
    lines = [f"Last {r['days']} days ({days[0]['date']} to {days[-1]['date']}, {r['timezone']})",
             f"  completed {t['completed']}: {t['onTime']} on time, {t['late']} late; {t['missed']} missed",
             f"  points    +{fmt_pts(t['earned'])} earned, -{fmt_pts(t['spent'])} spent, -{fmt_pts(t['penalties'])} penalties",
             f"  per day   {spark([d['completed'] for d in days])}",
             f"  12 weeks  {spark([w['completed'] for w in r['weekly']])}  ({' '.join(str(w['completed']) for w in r['weekly'][-4:])} lately)"]
    if r["byProject"]:
        lines.append("  by project " + ", ".join(f"{p['name']} {p['completed']}" for p in r["byProject"]))
    return "\n".join(lines) + "\n" + fmt_goals(r["goals"])


def fmt_project(r: dict) -> str:
    lines = [f"{r['project']['name']}: {r['open']} open, {r['completed']} completed, {r['overdue']} overdue,"
             f" {round(r['progress'] * 100)}% done" + ("" if r["subprojects"] else " (without sub-projects)"),
             f"  completed per week (8)  {spark([w['completed'] for w in r['weekly']])}",
             f"  open, last 28 days      {spark([d['remaining'] for d in r['burndown']])}"
             f"  ({r['burndown'][0]['remaining']} then, {r['burndown'][-1]['remaining']} now)"]
    lines += [f"  {c['name']}: {c['open']} open, {c['completed']} completed, {round(c['progress'] * 100)}%" for c in r["children"]]
    lines += [f"  {e['at'][:10]} {e['actor'] or 'Bounty'} {e['kind']} {e['data'].get('title', '')}" for e in r["activity"][:5]]
    return "\n".join(lines)


def cmd_insights(args):
    a = api(args)
    if args.project:
        p = find_project(a, args.project)
        r = a("GET", f"/api/insights/projects/{p['id']}", params={"subprojects": str(not args.no_subprojects).lower()})
        out(args, r, fmt_project(r))
    else:
        r = a("GET", "/api/insights", params={"days": args.days})
        out(args, r, fmt_insights(r))


def cmd_goals_show(args):
    g = api(args)("GET", "/api/goals")
    out(args, g, fmt_goals(g))


def _own(args):
    if args.member:
        raise CliError("Goals and days off are each member's own: you can read a member's, not change them.")
    return api(args)


def cmd_goals_set(args):
    body = {k: v for k, v in (("daily", args.daily), ("weekly", args.weekly), ("notify", args.notify)) if v is not None}
    if not body:
        raise CliError("Say what to set: --daily N, --weekly N, --notify or --no-notify.")
    a = _own(args)
    a("PATCH", "/api/goals", json=body)
    g = a("GET", "/api/goals")
    out(args, g, fmt_goals(g))


def cmd_daysoff_show(args):
    g = api(args)("GET", "/api/goals")
    out(args, g["settings"], fmt_goals(g))


def cmd_daysoff_set(args):
    days = [] if [d.lower() for d in args.days] == ["none"] else args.days
    a = _own(args)
    a("PATCH", "/api/goals", json={"daysOff": days})
    g = a("GET", "/api/goals")
    out(args, g["settings"], "Days off: " + (" ".join(g["settings"]["daysOff"]) or "none"))


def cmd_vacation_start(args):
    v = _own(args)("POST", "/api/goals/vacations", json={"start": args.start, "end": args.until, "note": args.note or ""})
    out(args, v, f"Vacation #{v['id']}: {v['start']} to {v['end'] or '(until you end it: bounty daysoff vacation end)'}."
        " Goal and habit streaks are paused; penalties still apply.")


def cmd_vacation_end(args):
    r = _own(args)("POST", "/api/goals/vacations/end")
    out(args, r, "Vacation ended: today counts again." if r["ended"] else "You're not on vacation.")


def cmd_vacation_rm(args):
    r = _own(args)("DELETE", f"/api/goals/vacations/{args.id}")
    out(args, r, f"Removed vacation #{args.id}.")


def add_insights_commands(cmd, actions) -> None:
    c = cmd("insights", cmd_insights, "what you got done: per day and week, points, on time vs late, goals"
            " (--member: a member you review)")
    c.add_argument("--days", type=int, default=7, help="how many days back (1 to 90, default 7)")
    c.add_argument("--project", help="one project's insights instead (name or id)")
    c.add_argument("--no-subprojects", action="store_true", help="with --project: leave its sub-projects out")

    act = actions(cmd("goals", None, "daily and weekly goals, and goal streaks"), "action")
    act("show", cmd_goals_show, "goals, progress and streaks")
    a = act("set", cmd_goals_set, "set your goals (0 turns one off)")
    a.add_argument("--daily", type=int, help="tasks a day")
    a.add_argument("--weekly", type=int, help="tasks a week (Monday to Sunday)")
    a.add_argument("--notify", action="store_true", default=None, help="notify you when the daily goal is reached")
    a.add_argument("--no-notify", dest="notify", action="store_false")

    act = actions(cmd("daysoff", None, "days off and vacations: they pause goal and habit streaks (not penalties)"),
                  "action")
    act("show", cmd_daysoff_show, "your days off and vacations")
    act("set", cmd_daysoff_set, "your weekdays off, e.g. sat sun (or: none)").add_argument("days", nargs="+")
    vac = actions(act("vacation", None, "vacation mode"), "vacation")
    a = vac("start", cmd_vacation_start, "start a vacation (today, or --from DATE)")
    a.add_argument("--from", dest="start", help="first day, YYYY-MM-DD (default today)")
    a.add_argument("--until", help="last day, YYYY-MM-DD (default: until you end it)")
    a.add_argument("--note")
    vac("end", cmd_vacation_end, "end the vacation going on now")
    vac("rm", cmd_vacation_rm, "delete a vacation").add_argument("id", type=int)
