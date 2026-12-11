"""Work sessions: the five-minute start (pressure and recovery, P3). Starting costs almost nothing, and stopping is fine.

    POST /api/tasks/{id}/start {minutes: 5 | 15 | 25}   one running session per member; starting while one runs
                                                       returns the running one (it doesn't start a second)
    POST /api/work/{id}/stop {outcome?}                done (the time ran out and you're finishing) or stopped
                                                       (early, which is a normal outcome with no consequence)
    GET  /api/work/current                             the running session, or null (the server holds the truth,
                                                       so a timer survives a reload)
    GET  /api/work                                     recent sessions

A session's `minutes` is the time it ran, up to what was planned plus a little ("keep going" is a new session). One
minute or more counts as real work: it adds to the task's `worked_min` (its effort progress) and, with the allowance
on, gives time back (allowance.relieve). Sessions never touch the ledger. The scheduler ends a session left running
EXPIRE_AFTER minutes past its plan, as `expired`, counting the planned minutes.
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends

from . import activity, members, tasks
from .db import Store, iso, now as utcnow, parse_time
from .tasks import TaskError

LENGTHS = (5, 15, 25)
EXPIRE_AFTER = 15  # minutes past the plan
OVERRUN = 5  # minutes past the plan that still count when stopped late


def to_dict(r, when: datetime | None = None) -> dict:
    t = when or utcnow()
    started = parse_time(r["started"])
    title = r["title"] if "title" in r.keys() else None
    return {"id": r["id"], "taskId": r["task_id"], "title": title, "started": r["started"],
            "plannedMin": r["planned_min"], "endsAt": iso(started + timedelta(minutes=r["planned_min"])),
            "ended": r["ended"], "minutes": r["minutes"], "outcome": r["outcome"], "running": r["ended"] is None,
            "elapsedSec": int(((parse_time(r["ended"]) if r["ended"] else t) - started).total_seconds())}


def _sql(where: str) -> str:
    return f"SELECT w.*, t.title FROM work_sessions w LEFT JOIN tasks t ON t.id = w.task_id WHERE {where}"


def current(store: Store, user_id: int) -> dict | None:
    r = store.one(_sql("w.user_id = ? AND w.ended IS NULL"), user_id)
    return to_dict(r) if r else None


def history(store: Store, user_id: int, limit: int = 50) -> list[dict]:
    return [to_dict(r) for r in store.all(_sql("w.user_id = ?") + " ORDER BY w.id DESC LIMIT ?", user_id,
                                          max(1, min(limit, 500)))]


def start(store: Store, user: dict, task_id: int, minutes: int = 5) -> dict:
    if minutes not in LENGTHS:
        raise TaskError(f"A session is {', '.join(map(str, LENGTHS))} minutes.")
    with store.tx():
        r = tasks.visible(store, user, task_id)
        if r["user_id"] != user["id"]:
            raise TaskError("Only the member whose task it is works on it.", 403)
        if r["status"] != "open":
            raise TaskError("This task isn't open.", 409)
        running = current(store, user["id"])
        if running:
            return {**running, "alreadyRunning": True}
        cur = store.run("INSERT INTO work_sessions (user_id, task_id, started, planned_min) VALUES (?, ?, ?, ?)",
                        user["id"], task_id, iso(), minutes)
        activity.record(store, user["id"], user["id"], "started", task_id, minutes=minutes)
    return {**to_dict(store.one(_sql("w.id = ?"), cur.lastrowid)), "alreadyRunning": False}


def _end(store: Store, r, outcome: str, when: datetime, actor: int | None) -> dict:
    started = parse_time(r["started"])
    ran = (when - started).total_seconds() / 60
    minutes = r["planned_min"] if outcome == "expired" else int(min(ran, r["planned_min"] + OVERRUN))
    with store.tx():
        done = store.run("UPDATE work_sessions SET ended = ?, minutes = ?, outcome = ? WHERE id = ? AND ended IS NULL",
                         iso(when), minutes, outcome, r["id"])
        if not done.rowcount:
            return to_dict(store.one(_sql("w.id = ?"), r["id"]), when)
        if minutes >= 1 and r["task_id"]:
            store.run("UPDATE tasks SET worked_min = worked_min + ? WHERE id = ?", minutes, r["task_id"])
        if r["task_id"]:
            activity.record(store, r["user_id"], actor, "stopped", r["task_id"], minutes=minutes, outcome=outcome)
    relief = 0
    if minutes >= 1:
        from . import allowance
        relief = allowance.relieve(store, r["user_id"], minutes, when)
    return {**to_dict(store.one(_sql("w.id = ?"), r["id"]), when), "reliefMin": relief}


def stop(store: Store, user: dict, session_id: int, outcome: str | None = None) -> dict:
    r = store.one("SELECT * FROM work_sessions WHERE id = ?", session_id)
    if not r or r["user_id"] != user["id"]:
        raise TaskError(f"No work session #{session_id}.", 404)
    if r["ended"]:
        return to_dict(store.one(_sql("w.id = ?"), session_id))
    t = utcnow()
    if outcome is None:
        outcome = "done" if t >= parse_time(r["started"]) + timedelta(minutes=r["planned_min"]) else "stopped"
    if outcome not in ("done", "stopped"):
        raise TaskError("outcome is done or stopped.")
    return _end(store, r, outcome, t, user["id"])


def expire(store: Store, when: datetime | None = None) -> int:
    """End sessions left running well past their plan (the scheduler)."""
    t = when or utcnow()
    n = 0
    for r in store.all("SELECT * FROM work_sessions WHERE ended IS NULL"):
        if t >= parse_time(r["started"]) + timedelta(minutes=r["planned_min"] + EXPIRE_AFTER):
            _end(store, r, "expired", t, None)
            n += 1
    return n


def worked_by_task(store: Store, user_id: int) -> dict[int, int]:
    return {r["id"]: r["worked_min"] for r in store.all(
        "SELECT id, worked_min FROM tasks WHERE user_id = ? AND status = 'open' AND worked_min > 0", user_id)}


def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.post("/api/tasks/{task_id}/start")
    def post_start(task_id: int, minutes: int = Body(5, embed=True), user: dict = Depends(current_user)):
        """Start a short session on a task (5, 15 or 25 minutes). With one running, returns that one."""
        return start(store, user, task_id, minutes)

    @rt.post("/api/work/{session_id}/stop")
    def post_stop(session_id: int, outcome: str | None = Body(None, embed=True), user: dict = Depends(current_user)):
        """End a session: done, or stopped (early is fine). Returns it, with `reliefMin` given back today."""
        return stop(store, user, session_id, outcome)

    @rt.get("/api/work/current")
    def get_current(member: int | None = None, user: dict = Depends(current_user)):
        return current(store, members.target(store, user, member))

    @rt.get("/api/work")
    def get_history(limit: int = 50, member: int | None = None, user: dict = Depends(current_user)):
        return history(store, members.target(store, user, member), limit)

    return rt
