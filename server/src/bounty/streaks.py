"""Streaks and history for each member's repeating tasks, worked out from the tasks themselves (nothing extra is stored).

Every occurrence of a repeating task shares a series: the first task's id, which later ones carry in `series`.
An occurrence that has been settled is one of:
    hit       done on time (and not rejected)
    late      done after its penalty was charged
    miss      its penalty was charged and it was never done
    rejected  the reviewer rejected it (from before partners replaced reviewers)
An open occurrence that isn't overdue yet is 'upcoming' and counts for nothing. Deleted occurrences with no
penalty are left out. The current streak is the run of hits ending at the newest settled occurrence;
"N of the last 10" counts hits among the newest ten settled ones. Late, missed and rejected all end a streak.

Days off (goals.py: weekdays off and vacations) pause a streak: a missed or late occurrence that was due on a
day off is left out (counted in `daysOff`), neither ending the streak nor adding to it. A hit on a day off still
counts. The penalty was charged all the same: days off never change the ledger.
"""

from . import goals
from .db import Store, parse_time

WINDOW = 10
KEEP = 30  # outcomes returned per series, oldest first


def outcome(r) -> str | None:
    if r["status"] == "rejected":
        return "rejected"
    if r["done_at"]:
        late = r["penalized"] or (r["due"] and parse_time(r["done_at"]) > parse_time(r["due"]))
        return "late" if late else "hit"
    if r["penalized"]:
        return "miss"
    if r["status"] == "archived":
        return None
    return "upcoming"


def _stats(rows: list, off=None) -> dict:
    outs = [(r, outcome(r)) for r in rows]
    if off:
        outs = [(r, "off" if o in ("miss", "late") and r["due"] and off.at(r["due"]) else o) for r, o in outs]
    settled = [o for _, o in outs if o not in (None, "upcoming", "off")]
    current = 0
    for o in reversed(settled):
        if o != "hit":
            break
        current += 1
    best = run = 0
    for o in settled:
        run = run + 1 if o == "hit" else 0
        best = max(best, run)
    recent = settled[-WINDOW:]
    latest = rows[-1]
    upcoming = next((r for r, o in reversed(outs) if o == "upcoming"), None)
    return {
        "series": latest["series"] or latest["id"], "title": latest["title"], "repeat": latest["rrule"],
        "current": current, "best": best,
        "recent": {"hits": recent.count("hit"), "of": len(recent)},
        "total": {"hits": settled.count("hit"), "of": len(settled)},
        "outcomes": settled[-KEEP:],
        "next": {"taskId": upcoming["id"], "due": upcoming["due"]} if upcoming else None,
        "active": any(r["status"] == "open" for r in rows),
        "daysOff": sum(o == "off" for _, o in outs),
    }


def list_streaks(store: Store, user_id: int, include_ended: bool = False) -> list[dict]:
    groups: dict[int, list] = {}
    for r in store.all("SELECT * FROM tasks WHERE user_id = ? AND (series IS NOT NULL OR rrule IS NOT NULL) ORDER BY id",
                       user_id):
        groups.setdefault(r["series"] or r["id"], []).append(r)
    off = goals.days_off(store, user_id)
    stats = [_stats(rows, off) for rows in groups.values()]
    if not include_ended:
        stats = [s for s in stats if s["active"]]
    return sorted(stats, key=lambda s: (-s["current"], s["title"].lower()))
