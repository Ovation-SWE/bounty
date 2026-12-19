"""Work sessions: the five-minute start (pressure and recovery, P3). Starting costs almost nothing, and stopping is fine.

    POST /api/tasks/{id}/start {minutes: 5 | 15 | 25}   one running session per member; starting while one runs
                                                       returns the running one (it doesn't start a second)
    POST /api/work/{id}/stop {outcome?}                done (the time ran out and you're finishing) or stopped
                                                       (early, which is a normal outcome with no consequence)
    GET  /api/work/current                             the running session, or null (the server holds the truth,
                                                       so a timer survives a reload)
    GET  /api/work                                     recent sessions

Focus together: a session started with `together` is visible to the people the member is connected to (a contact
either way, a partner either way, a shared project: members.connected), as "Sam is focusing until 3:40", never with
the task. `invite` notifies some of them. Anyone connected may join (`POST /api/focus/{group}/join`): their own session
on their own task, ending when the group's does. Each session is still its member's own: same minutes, same relief,
no ledger. `GET /api/focus` lists the groups running now that the member may join.

    GET  /api/focus                                    {groups: [{id, endsAt, people: [{id, name}], joined}]}
    POST /api/focus/{group_id}/join {taskId}           start your own session in that group

A session's `minutes` is the time it ran, up to what was planned plus a little ("keep going" is a new session). One
minute or more counts as real work: it adds to the task's `worked_min` (its effort progress) and, with the allowance
on, gives time back (allowance.relieve). Sessions never touch the ledger. The scheduler ends a session left running
EXPIRE_AFTER minutes past its plan, as `expired`, counting the planned minutes.
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends

from . import activity, members, notify, tasks
from .db import Store, iso, now as utcnow, parse_time
from .tasks import TaskError

LENGTHS = (5, 15, 25)
EXPIRE_AFTER = 15  # minutes past the plan
OVERRUN = 5  # minutes past the plan that still count when stopped late


def to_dict(r, when: datetime | None = None) -> dict:
    t = when or utcnow()
    started = parse_time(r["started"])
    title = r["title"] if "title" in r.keys() else None
    keys = r.keys()
    return {"id": r["id"], "taskId": r["task_id"], "title": title, "started": r["started"],
            "together": bool(r["together"]) if "together" in keys else False,
            "groupId": r["group_id"] if "group_id" in keys else None,
            "plannedMin": r["planned_min"], "endsAt": iso(started + timedelta(minutes=r["planned_min"])),
            "ended": r["ended"], "minutes": r["minutes"], "outcome": r["outcome"], "running": r["ended"] is None,
            "elapsedSec": int(((parse_time(r["ended"]) if r["ended"] else t) - started).total_seconds())}


def _sql(where: str) -> str:
    return f"SELECT w.*, t.title FROM work_sessions w LEFT JOIN tasks t ON t.id = w.task_id WHERE {where}"


def current(store: Store, user_id: int) -> dict | None:
    r = store.one(_sql("w.user_id = ? AND w.ended IS NULL"), user_id)
    if not r:
        return None
    out = to_dict(r)
    if r["group_id"] is not None:  # who else is in it right now
        out["with"] = [{"id": o["id"], "name": o["name"]} for o in store.all(
            "SELECT u.id, u.name FROM work_sessions w JOIN users u ON u.id = w.user_id WHERE w.group_id = ?"
            " AND w.ended IS NULL AND w.user_id != ? ORDER BY w.id", r["group_id"], user_id)]
    return out


def history(store: Store, user_id: int, limit: int = 50) -> list[dict]:
    return [to_dict(r) for r in store.all(_sql("w.user_id = ?") + " ORDER BY w.id DESC LIMIT ?", user_id,
                                          max(1, min(limit, 500)))]


def _own_open_task(store: Store, user: dict, task_id: int):
    r = tasks.visible(store, user, task_id)
    if r["user_id"] != user["id"]:
        raise TaskError("Only the member whose task it is works on it.", 403)
    if r["status"] != "open":
        raise TaskError("This task isn't open.", 409)
    return r


def start(store: Store, user: dict, task_id: int, minutes: int = 5, together: bool = False,
          invite: list | None = None) -> dict:
    if minutes not in LENGTHS:
        raise TaskError(f"A session is {', '.join(map(str, LENGTHS))} minutes.")
    guests = []
    for who in invite or []:
        try:
            m = members.find(store, who, user)
        except members.AccessError as e:
            raise TaskError(str(e), 404) from None
        if m["id"] != user["id"] and not members.connected(store, user["id"], m["id"]):
            raise TaskError(f"You and {m['name']} aren't connected here (a contact, a partner or a shared project).", 403)
        if m["id"] != user["id"]:
            guests.append(m["id"])
    together = together or bool(guests)
    with store.tx():
        _own_open_task(store, user, task_id)
        running = current(store, user["id"])
        if running:
            return {**running, "alreadyRunning": True}
        cur = store.run("INSERT INTO work_sessions (user_id, task_id, started, planned_min, together) VALUES (?, ?, ?, ?, ?)",
                        user["id"], task_id, iso(), minutes, int(together))
        if together:
            store.run("UPDATE work_sessions SET group_id = id WHERE id = ?", cur.lastrowid)
        activity.record(store, user["id"], user["id"], "started", task_id, minutes=minutes)
    for g in guests:
        notify.send(store, g, f"{user['name']} is focusing for {minutes} minutes",
                    "Join them: pick one of your own tasks and work alongside.", "/#focus")
    return {**to_dict(store.one(_sql("w.id = ?"), cur.lastrowid)), "alreadyRunning": False}


def groups(store: Store, user: dict, when: datetime | None = None) -> dict:
    """Focus groups running now that `user` is in or may join (someone connected to them is in it)."""
    t = when or utcnow()
    rows = store.all("SELECT w.*, u.name FROM work_sessions w JOIN users u ON u.id = w.user_id"
                     " WHERE w.ended IS NULL AND w.together = 1 AND w.group_id IS NOT NULL ORDER BY w.group_id, w.id")
    by: dict[int, list] = {}
    for r in rows:
        by.setdefault(r["group_id"], []).append(r)
    out = []
    for gid, rs in by.items():
        ids = [r["user_id"] for r in rs]
        if user["id"] not in ids and not any(members.connected(store, user["id"], i) for i in ids):
            continue
        ends = max(parse_time(r["started"]) + timedelta(minutes=r["planned_min"]) for r in rs)
        if ends <= t:
            continue
        out.append({"id": gid, "endsAt": iso(ends), "joined": user["id"] in ids,
                    "leftMin": max(1, int((ends - t).total_seconds() // 60)),
                    "people": [{"id": r["user_id"], "name": r["name"]} for r in rs]})
    return {"groups": out}


def join(store: Store, user: dict, group_id: int, task_id: int) -> dict:
    """Start your own session on your own task in a running focus group, ending when the group does."""
    t = utcnow()
    g = next((x for x in groups(store, user, t)["groups"] if x["id"] == group_id), None)
    if g is None:
        raise TaskError("That focus session has ended, or isn't one you can join.", 404)
    if g["joined"]:
        running = current(store, user["id"])
        return {**running, "alreadyRunning": True}
    left = (parse_time(g["endsAt"]) - t).total_seconds() / 60
    minutes = max(1, min(max(LENGTHS), int(-(-left // 1))))
    with store.tx():
        _own_open_task(store, user, task_id)
        running = current(store, user["id"])
        if running:
            raise TaskError("Stop the session you're in first.", 409)
        store.run("INSERT INTO work_sessions (user_id, task_id, started, planned_min, together, group_id)"
                        " VALUES (?, ?, ?, ?, 1, ?)", user["id"], task_id, iso(t), minutes, group_id)
        activity.record(store, user["id"], user["id"], "started", task_id, minutes=minutes, together=group_id)
    return {**current(store, user["id"]), "alreadyRunning": False}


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
    def post_start(task_id: int, minutes: int = Body(5, embed=True), together: bool = Body(False, embed=True),
                   invite: list[int | str] | None = Body(None, embed=True), user: dict = Depends(current_user)):
        """Start a short session on a task (5, 15 or 25 minutes). With one running, returns that one. `together`:
        people you're connected to may see it and join; `invite`: tell some of them (ids or names)."""
        return start(store, user, task_id, minutes, together, invite)

    @rt.get("/api/focus")
    def get_focus(user: dict = Depends(current_user)):
        """Focus-together sessions running now that you're in or may join (no task titles)."""
        return groups(store, user)

    @rt.post("/api/focus/{group_id}/join")
    def post_join(group_id: int, taskId: int = Body(..., embed=True), user: dict = Depends(current_user)):
        """Join a focus group with one of your own open tasks; your session ends when theirs does."""
        return join(store, user, group_id, taskId)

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
