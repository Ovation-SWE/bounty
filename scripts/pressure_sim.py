"""Replay a member's real tasks through the pressure model, day by day, to see the allowance it would have given.

    cd server && uv run python ../scripts/pressure_sim.py --member me
    cd server && uv run python ../scripts/pressure_sim.py --db ~/.bounty/bounty.db --member 1 --from 2026-09-01 \\
        --focus 180 --curve 1.5 --svg /tmp/allowance.svg

Reads the database read-only (nothing is written). For each local day at --at (default 09:00) it rebuilds the open
task list as it stood then (created by then, not yet done or deleted), with the work-session minutes finished by
then, runs bounty.pressure.compute, and applies the daily budget rule (a fall of at most --max-drop a day, never
below the floor). It prints a table, the largest one-day drops with the tasks behind them, and writes an SVG.

Limits: due dates are today's (a task re-planned since then shows its new time), and deleted tasks count until
their last update. Constants are flags so they can be tuned against real history before anything is changed.
"""

import argparse
import sqlite3
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server" / "src"))

from bounty import pressure  # noqa: E402
from bounty.goals import DaysOff  # noqa: E402


def parse(s: str | None) -> datetime | None:
    if not s:
        return None
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def cols(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def setting(conn, uid: int, key: str, default):
    import json
    r = conn.execute("SELECT value FROM user_settings WHERE user_id = ? AND key = ?", (uid, key)).fetchone()
    return json.loads(r[0]) if r else default


def load(conn, uid: int):
    c = cols(conn, "tasks")
    eff = "effort_min" if "effort_min" in c else "NULL"
    rows = conn.execute(
        f"SELECT id, title, parent_id, {eff}, duration_min, due, priority, created, done_at, status, updated"
        f" FROM tasks WHERE user_id = ?", (uid,)).fetchall() if "updated" in c else conn.execute(
        f"SELECT id, title, parent_id, {eff}, duration_min, due, priority, created, done_at, status, NULL"
        f" FROM tasks WHERE user_id = ?", (uid,)).fetchall()
    sessions = []
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'work_sessions'").fetchone():
        sessions = conn.execute("SELECT task_id, ended, minutes FROM work_sessions WHERE user_id = ? AND ended IS NOT NULL",
                                (uid,)).fetchall()
    return rows, sessions


def snapshot(rows, sessions, t: datetime) -> list[dict]:
    worked: dict[int, int] = {}
    for tid, ended, minutes in sessions:
        if tid and parse(ended) <= t:
            worked[tid] = worked.get(tid, 0) + (minutes or 0)
    open_, kids = [], set()
    for r in rows:
        tid, title, parent, effort, dur, due, prio, created, done_at, status, updated = r
        c = parse(created)
        if c is None or c > t:
            continue
        if parent:
            kids.add(parent)
        if done_at and parse(done_at) <= t:
            continue
        if status == "deleted" and (parse(updated) or c) <= t:
            continue
        if status not in ("open", "deleted") and not done_at:
            continue
        open_.append({"id": tid, "title": title, "parentId": parent, "effort": effort, "durationMin": dur,
                      "workedMin": worked.get(tid, 0), "due": parse(due), "priority": prio or 4, "created": c})
    for x in open_:
        x["hasChildren"] = x["id"] in kids
    return open_


def svg(days: list[tuple[date, int]], floor: int, default: int) -> str:
    w, h, pad = 760, 240, 36
    n = max(1, len(days) - 1)
    x = lambda i: pad + (w - 2 * pad) * i / n  # noqa: E731
    y = lambda v: h - pad - (h - 2 * pad) * (v - 0) / max(1, default)  # noqa: E731
    pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, (_, v) in enumerate(days))
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" font-family="sans-serif" font-size="11">',
             f'<rect width="{w}" height="{h}" fill="#fff"/>',
             f'<line x1="{pad}" x2="{w - pad}" y1="{y(floor):.1f}" y2="{y(floor):.1f}" stroke="#c66" stroke-dasharray="4"/>',
             f'<text x="{w - pad}" y="{y(floor) - 4:.1f}" text-anchor="end" fill="#c66">floor {floor}</text>',
             f'<line x1="{pad}" x2="{w - pad}" y1="{y(default):.1f}" y2="{y(default):.1f}" stroke="#999" stroke-dasharray="2"/>',
             f'<text x="{w - pad}" y="{y(default) - 4:.1f}" text-anchor="end" fill="#666">default {default}</text>',
             f'<polyline points="{pts}" fill="none" stroke="#2a6fdb" stroke-width="2"/>']
    if days:
        lines += [f'<text x="{pad}" y="{h - 10}">{days[0][0]}</text>',
                  f'<text x="{w - pad}" y="{h - 10}" text-anchor="end">{days[-1][0]}</text>']
    lines.append("</svg>")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(Path.home() / ".bounty" / "bounty.db"))
    ap.add_argument("--member", required=True, help="name or id")
    ap.add_argument("--from", dest="start", help="YYYY-MM-DD (default: 60 days ago)")
    ap.add_argument("--to", dest="end", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--at", default="09:00", help="local time of each day's reading")
    ap.add_argument("--svg", default="pressure_sim.svg")
    for flag, key in (("--default", "allowanceDefaultMin"), ("--floor", "allowanceFloorMin"), ("--focus", "focusMinPerDay"),
                      ("--default-effort", "defaultEffortMin"), ("--horizon", "horizonDays")):
        ap.add_argument(flag, dest=key, type=int)
    ap.add_argument("--curve", dest="curve", type=float)
    ap.add_argument("--window", dest="workWindow")
    ap.add_argument("--max-drop", dest="maxDropPerDay", type=float)
    args = ap.parse_args()

    conn = sqlite3.connect(f"file:{Path(args.db).expanduser()}?mode=ro", uri=True)
    who = conn.execute("SELECT id, name FROM users WHERE name = ? OR CAST(id AS TEXT) = ?",
                       (args.member, args.member)).fetchone()
    if not who:
        sys.exit(f"No member {args.member!r} in {args.db}.")
    uid = who[0]
    from bounty.recovery import SETTINGS
    s = {k: setting(conn, uid, k, d) for k, (d, _) in SETTINGS.items()}
    for k in ("allowanceDefaultMin", "allowanceFloorMin", "focusMinPerDay", "defaultEffortMin", "horizonDays",
              "curve", "workWindow", "maxDropPerDay"):
        if getattr(args, k) is not None:
            s[k] = getattr(args, k)
    tz = ZoneInfo(setting(conn, uid, "timezone", None) or "UTC")
    vac = conn.execute("SELECT start_day, end_day FROM vacations WHERE user_id = ?", (uid,)).fetchall() \
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'vacations'").fetchone() else []
    off = DaysOff(setting(conn, uid, "daysOff", []), vac, tz)
    paused = lambda d: False  # noqa: E731
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'pauses'").fetchone():
        pr = [(date.fromisoformat(a), date.fromisoformat(b)) for a, b in
              conn.execute("SELECT first_day, last_day FROM pauses WHERE user_id = ?", (uid,))]
        paused = lambda d: any(a <= d <= b for a, b in pr)  # noqa: E731
    cal = pressure.Calendar(tz, off, paused)
    rows, sessions = load(conn, uid)

    today = datetime.now(tz).date()
    end = date.fromisoformat(args.end) if args.end else today
    start = date.fromisoformat(args.start) if args.start else end - timedelta(days=60)
    hh, mm = map(int, args.at.split(":"))

    print(f"member {who[1]} (#{uid}), {start} to {end} at {args.at} {tz}; default {s['allowanceDefaultMin']}, "
          f"floor {s['allowanceFloorMin']}, focus {s['focusMinPerDay']}/day in {s['workWindow']}, curve {s['curve']}")
    print(f"\n{'day':<11} {'open':>5} {'load':>6} {'raw':>5} {'budget':>7}  binding")
    days, prev, out = [], None, []
    d = start
    while d <= end:
        t = datetime.combine(d, time(hh, mm), tzinfo=tz)
        items = pressure.items_of(snapshot(rows, sessions, t), s)
        m = pressure.compute(items, s, t, cal, forecast=False)
        budget = m["allowanceMin"]
        if prev is not None and not m["paused"]:
            budget = max(budget, int(prev * (1 - s["maxDropPerDay"]) + 0.5))
        budget = min(max(budget, s["allowanceFloorMin"]), s["allowanceDefaultMin"])
        b = m["binding"]
        why = "" if not b else (f"{'overdue' if b['overdue'] else b['deadline'][:10]}: {b['demandMin']} min / "
                                f"{b['capacityMin']} min; " + ", ".join(i["title"][:24] for i in b["items"][:3]))
        print(f"{d.isoformat():<11} {len(items):>5} {m['load']:>6.2f} {m['allowanceMin']:>5} {budget:>7}  {why}")
        out.append((d, budget, m))
        days.append((d, budget))
        prev = budget
        d += timedelta(days=1)

    drops = sorted(((out[i - 1][1] - out[i][1], out[i]) for i in range(1, len(out))), key=lambda x: -x[0])[:5]
    print("\nlargest one-day drops:")
    for drop, (d, budget, m) in drops:
        if drop <= 0:
            break
        b = m["binding"] or {"items": []}
        print(f"  {d}  -{drop} min (to {budget}): " + ", ".join(f"{i['title'][:30]} ({i['minutes']} min)" for i in b["items"][:4]))
    if not drops or drops[0][0] <= 0:
        print("  none")
    Path(args.svg).write_text(svg(days, s["allowanceFloorMin"], s["allowanceDefaultMin"]))
    print(f"\nwrote {args.svg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
