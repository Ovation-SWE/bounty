"""Insights: what a member got done, read from their tasks, ledger and activity (nothing extra is stored).

Productivity (`GET /api/insights`): completions per day (the last `days`) and per week (the last 12), points
earned, spent and lost to penalties per day and week (the member's own ledger entries), completed on time vs
late vs missed, completions by project, and goals (goals.progress). Days are the member's own (their timezone).
    completed  done or approved (awaiting review counts; a rejection takes it back)
    on time    completed with no penalty charged and not after its due time
    late       completed after its due time or after its penalty was charged
    missed     its penalty was charged (due in the window) and it was never done
    earned     earn entries less revokes; spent: spends; penalties: penalty entries (adjustments are left out)

Project insights (`GET /api/insights/projects/{id}`, with its sub-projects unless subprojects=false): open,
completed and overdue counts, progress (completed / (open + completed)), completions per week (8 weeks), a
burn-down of the last 28 days (tasks still open at the end of each day, and completed that day), each
direct sub-project's counts, and the project's recent activity.

All counting is SQL aggregation over indexes (migrations._goals_days_off). A reviewer reads a member's insights
with `member`; a project's insights go to whoever may see its member.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import activity, goals, members
from .db import Store, iso, now as utcnow, points

MAX_DAYS = 90
WEEKS = 12
PROJECT_WEEKS = 8
BURNDOWN_DAYS = 28


class InsightError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _money(store: Store, user_id: int, tz, start: datetime, end: datetime) -> dict[str, dict]:
    """Per local day: earned, spent and penalties, in points."""
    expr, eargs = goals.day_sql("at", tz, start, end)
    out: dict[str, dict] = {}
    for r in store.all(f"SELECT {expr} AS d, kind, SUM(points) AS p FROM entries WHERE user_id = ? AND at >= ?"
                       f" AND at < ? AND kind IN ('earn', 'revoke', 'spend', 'penalty') GROUP BY d, kind",
                       *eargs, user_id, iso(start), iso(end)):
        day = out.setdefault(r["d"], {"earned": 0, "spent": 0, "penalties": 0})
        key = {"earn": "earned", "revoke": "earned", "spend": "spent", "penalty": "penalties"}[r["kind"]]
        day[key] += r["p"] if key == "earned" else -r["p"]
    return out


def productivity(store: Store, user_id: int, days: int = 7, when: datetime | None = None) -> dict:
    if not 1 <= days <= MAX_DAYS:
        raise InsightError(f"days must be 1 to {MAX_DAYS}.")
    tz = goals.zone(store, user_id)
    today = goals.local_today(store, user_id, when)
    first = today - timedelta(days=days - 1)
    first_week = goals.monday(today) - timedelta(weeks=WEEKS - 1)
    start = goals.day_start(min(first, first_week), tz)
    end = goals.day_start(today + timedelta(days=1), tz)
    done = goals.completions_by_day(store, user_id, tz, start, end)
    money = _money(store, user_id, tz, start, end)
    zero = {"earned": 0, "spent": 0, "penalties": 0}

    def bucket(day_list):
        m = {k: sum(money.get(x.isoformat(), zero)[k] for x in day_list) for k in zero}
        return {"completed": sum(done.get(x.isoformat(), 0) for x in day_list), **{k: points(v) for k, v in m.items()}}

    daily = [{"date": (first + timedelta(days=i)).isoformat(), **bucket([first + timedelta(days=i)])}
             for i in range(days)]
    weekly = []
    for w in range(WEEKS):
        mon = first_week + timedelta(weeks=w)
        weekly.append({"week": mon.isoformat(), **bucket([mon + timedelta(days=i) for i in range(7) if mon + timedelta(days=i) <= today])})

    w_start, w_end = iso(goals.day_start(first, tz)), iso(end)
    r = store.one(f"SELECT COUNT(*) AS n, COUNT(*) FILTER (WHERE penalized = 0 AND (due IS NULL OR done_at <= due)) AS on_time"
                  f" FROM tasks WHERE user_id = ? AND done_at IS NOT NULL AND done_at >= ? AND done_at < ? AND {goals.DONE}",
                  user_id, w_start, w_end)
    missed = store.one("SELECT COUNT(*) AS n FROM tasks WHERE user_id = ? AND penalized = 1 AND done_at IS NULL"
                       " AND due >= ? AND due < ? AND status != 'rejected'", user_id, w_start, w_end)["n"]
    by_project = [{"id": p["id"], "name": p["name"] or "No project", "color": p["color"] or "", "completed": p["n"]}
                  for p in store.all(f"SELECT t.project_id AS id, p.name, p.color, COUNT(*) AS n FROM tasks t"
                                     f" LEFT JOIN projects p ON p.id = t.project_id WHERE t.user_id = ?"
                                     f" AND t.done_at IS NOT NULL AND t.done_at >= ? AND t.done_at < ? AND t.{goals.DONE}"
                                     f" GROUP BY t.project_id ORDER BY n DESC, p.name LIMIT 8", user_id, w_start, w_end)]
    totals = {k: round(sum(d[k] for d in daily), 2) for k in zero}
    return {
        "member": user_id, "days": days, "today": today.isoformat(), "timezone": getattr(tz, "key", "UTC"),
        "daily": daily, "weekly": weekly,
        "totals": {"completed": r["n"], "onTime": r["on_time"], "late": r["n"] - r["on_time"], "missed": missed, **totals},
        "byProject": by_project,
        "goals": goals.progress(store, user_id, when),
    }


def _project_ids(store: Store, project_id: int, user_id: int, subprojects: bool) -> list[tuple[int, int | None, str]]:
    """[(id, parent_id, name)]: the project, and with `subprojects` everything under it."""
    if not subprojects:
        r = store.one("SELECT id, parent_id, name FROM projects WHERE id = ?", project_id)
        return [(r["id"], r["parent_id"], r["name"])]
    return [(r["id"], r["parent_id"], r["name"]) for r in store.all(
        "WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT p.id FROM projects p JOIN sub ON p.parent_id = sub.id"
        " WHERE p.user_id = ?) SELECT p.id, p.parent_id, p.name FROM projects p JOIN sub ON sub.id = p.id",
        project_id, user_id)]


def project(store: Store, viewer: dict, project_id: int, subprojects: bool = True, when: datetime | None = None) -> dict:
    p = store.one("SELECT * FROM projects WHERE id = ?", project_id)
    if not p or not members.can_view(store, viewer, p["user_id"]):
        raise InsightError(f"No project #{project_id}.", 404)
    uid = p["user_id"]
    tz = goals.zone(store, uid)
    now = when or utcnow()
    today = goals.local_today(store, uid, when)
    tree = _project_ids(store, project_id, uid, subprojects)
    ids = [t[0] for t in tree]
    marks = ",".join("?" * len(ids))
    inp = f" AND project_id IN ({marks})"

    per = {r["project_id"]: r for r in store.all(
        f"SELECT project_id, COUNT(*) FILTER (WHERE status = 'open') AS open,"
        f" COUNT(*) FILTER (WHERE {goals.DONE}) AS completed,"
        f" COUNT(*) FILTER (WHERE status = 'open' AND due < ?) AS overdue"
        f" FROM tasks WHERE user_id = ?{inp} GROUP BY project_id", iso(now), uid, *ids)}

    def counts(pids) -> dict:
        o = sum(per[i]["open"] for i in pids if i in per)
        c = sum(per[i]["completed"] for i in pids if i in per)
        return {"open": o, "completed": c, "overdue": sum(per[i]["overdue"] for i in pids if i in per),
                "progress": round(c / (o + c), 3) if o + c else 0}

    children: dict[int | None, list[int]] = {}
    for i, parent, _ in tree:
        children.setdefault(parent, []).append(i)

    def subtree(i) -> list[int]:
        return [i, *[x for c in children.get(i, []) for x in subtree(c)]]

    first_week = goals.monday(today) - timedelta(weeks=PROJECT_WEEKS - 1)
    first_day = today - timedelta(days=BURNDOWN_DAYS - 1)
    start = goals.day_start(min(first_week, first_day), tz)
    end = goals.day_start(today + timedelta(days=1), tz)
    done = goals.completions_by_day(store, uid, tz, start, end, inp, tuple(ids))
    weekly = [{"week": (first_week + timedelta(weeks=w)).isoformat(),
               "completed": sum(done.get((first_week + timedelta(weeks=w, days=i)).isoformat(), 0) for i in range(7))}
              for w in range(PROJECT_WEEKS)]

    # still open at the end of each day: made before then, and not completed by then (rejected and archived
    # tasks are left out: when they left the list isn't known)
    bounds = [iso(goals.day_start(first_day + timedelta(days=i + 1), tz)) for i in range(BURNDOWN_DAYS)]
    cols = ", ".join(f"COUNT(*) FILTER (WHERE created < ? AND (done_at IS NULL OR done_at >= ?)) AS b{i}"
                     for i in range(BURNDOWN_DAYS))
    r = store.one(f"SELECT {cols} FROM tasks WHERE user_id = ?{inp} AND status NOT IN ('rejected', 'archived')",
                  *[b for b in bounds for _ in (0, 1)], uid, *ids)
    burndown = [{"date": (first_day + timedelta(days=i)).isoformat(), "remaining": r[f"b{i}"],
                 "completed": done.get((first_day + timedelta(days=i)).isoformat(), 0)} for i in range(BURNDOWN_DAYS)]

    recent = [activity.to_dict(a) for a in store.all(
        f"SELECT a.*, u.name AS actor FROM activity a JOIN tasks t ON t.id = a.task_id"
        f" LEFT JOIN users u ON u.id = a.actor_id WHERE a.user_id = ? AND t.project_id IN ({marks})"
        f" ORDER BY a.id DESC LIMIT 10", uid, *ids)]
    names = {i: n for i, _, n in tree}
    return {
        "project": {"id": p["id"], "name": p["name"], "color": p["color"]}, "member": uid,
        "subprojects": subprojects, "today": today.isoformat(),
        **counts(ids),
        "children": [{"id": c, "name": names[c], **counts(subtree(c))}
                     for c in sorted(children.get(project_id, []), key=lambda c: names[c].lower())] if subprojects else [],
        "weekly": weekly, "burndown": burndown, "activity": recent,
    }


# --- routes --------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    r = APIRouter()

    @r.get("/api/insights")
    def get_insights(days: int = 7, member: int | None = None, user: dict = Depends(current_user)):
        """Your productivity (or, as their reviewer, `member`'s) over the last `days` (1 to 90)."""
        return productivity(store, members.target(store, user, member), days)

    @r.get("/api/insights/projects/{project_id}")
    def get_project_insights(project_id: int, subprojects: bool = True, member: int | None = None,
                             user: dict = Depends(current_user)):
        return project(store, user, project_id, subprojects)

    @r.get("/api/goals")
    def get_goals(member: int | None = None, user: dict = Depends(current_user)):
        """Goals, days off, progress and goal streaks: yours, or a member's you review."""
        return goals.progress(store, members.target(store, user, member))

    @r.patch("/api/goals")
    def patch_goals(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """Your own goals: {daily, weekly, daysOff: ["sat", "sun"], notify}."""
        return goals.update(store, user, data)

    @r.post("/api/goals/vacations")
    def post_vacation(start: str | None = Body(None), end: str | None = Body(None), note: str = Body(""),
                      user: dict = Depends(current_user)):
        """A vacation (days off) from `start` (default today) to `end` (inclusive; none: until you end it)."""
        return goals.add_vacation(store, user, start, end, note)

    @r.post("/api/goals/vacations/end")
    def end_vacation(user: dict = Depends(current_user)):
        return goals.end_vacation(store, user)

    @r.delete("/api/goals/vacations/{vacation_id}")
    def delete_vacation(vacation_id: int, user: dict = Depends(current_user)):
        return goals.delete_vacation(store, user, vacation_id)

    return r
