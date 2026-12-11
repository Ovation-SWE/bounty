"""Welcome back, gentle nudges and the weekly fresh start (pressure and recovery, P2).

After an absence the app never greets the member with a wall of overdue items: the first screen is "Welcome back."
with one small suggested step and a Fresh start that moves every overdue task to a fresh-start landmark.

`users.last_active` is when the member last *did* something: any write through /api/* (see app.current_user), or the
web app's `POST /api/active` when it is opened. Background polls (the Android poller, the Mac menu bar, the web app's
own refresh) are reads, so they don't count. It is written at most once an hour.

    GET  /api/comeback              {show, daysAway, overdue, open, suggestion, freshStart}; read it before anything
                                    else when the app opens, since opening the app counts as being back
    POST /api/comeback/fresh-start  move every overdue task to the landmark, through bulk.py (each task through
                                    changes.py: with a reviewer some may wait for them, and the answer says how many)
    POST /api/active                "I'm here": the welcome-back screen's Not now, and the web app on open

Nudges (scheduler): after `nudgeDays` away, one notification: "Nothing is on fire. One small thing when you're ready:
<first step>". At most one per absence, and after three absences in a row with a nudge and nothing finished in
between, no more until the member finishes something. Never on a day off or a vacation.

The weekly fresh start: on `weeklyReviewDay` from 6pm (and on the first of the month), one notification opens the
planning sheet: up to three tasks for the coming week, a cue for each, and the overdue ones moved to a landmark.
The picks are kept as `weekFocus` and shown on Today.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import bulk, changes, goals, members, notify, recovery, tasks
from .db import Store, iso, now as utcnow, parse_time
from .tasks import TaskError

TOUCH_EVERY = timedelta(hours=1)
MAX_NUDGES_IN_A_ROW = 3
MAX_FOCUS = 3


def touch(store: Store, user_id: int, when: datetime | None = None) -> None:
    """The member is here. Writes users.last_active at most once an hour (remembered per store, so most requests
    skip the write)."""
    t = when or utcnow()
    if not hasattr(store, "touched"):
        store.touched = {}
    _touched = store.touched
    last = _touched.get(user_id)
    if last is not None and t - last < TOUCH_EVERY and last <= t:
        return
    store.run("UPDATE users SET last_active = ? WHERE id = ? AND (last_active IS NULL OR last_active < ?)",
              iso(t), user_id, iso(t - TOUCH_EVERY))
    _touched[user_id] = t


def last_active(store: Store, user_id: int) -> datetime | None:
    r = store.one("SELECT last_active FROM users WHERE id = ?", user_id)
    return parse_time(r["last_active"]) if r and r["last_active"] else None


def _open_sql(user_id: int) -> tuple[str, list]:
    return "user_id = ? AND status = 'open'", [user_id]


def suggestion(store: Store, user_id: int, when: datetime | None = None) -> dict | None:
    """One task to start with: one with a first step (least dreaded, smallest, soonest due); if none has a first
    step, the most pressing task, with a prompt to add one."""
    where, args = _open_sql(user_id)
    r = store.one(f"SELECT * FROM tasks WHERE {where} AND first_step != '' ORDER BY COALESCE(dread, 0),"
                  " COALESCE(effort_min, duration_min, 100000), due IS NULL, due, id LIMIT 1", *args)
    if r:
        return {"kind": "step", "task": tasks.to_dict(r), "text": f"Smallest next step: {r['first_step']}"}
    r = store.one(f"SELECT * FROM tasks WHERE {where} ORDER BY due IS NULL, due, priority, id LIMIT 1", *args)
    if r:
        return {"kind": "addStep", "task": tasks.to_dict(r), "text": f"What's one small first step for “{r['title']}”?"}
    return None


def _overdue_ids(store: Store, user_id: int, when: datetime) -> list[int]:
    return [r["id"] for r in store.all("SELECT id FROM tasks WHERE user_id = ? AND status = 'open' AND due < ?"
                                       " ORDER BY due LIMIT 500", user_id, iso(when))]


def comeback(store: Store, user: dict, member: int | None = None, when: datetime | None = None) -> dict:
    uid = members.target(store, user, member)
    t = when or utcnow()
    s = recovery.settings(store, uid)
    last = last_active(store, uid)
    away = (t - last).total_seconds() / 86400 if last else 0
    counts = store.one("SELECT COUNT(*) AS n, COUNT(*) FILTER (WHERE due < ?) AS od FROM tasks"
                       " WHERE user_id = ? AND status = 'open'", iso(t), uid)
    to = recovery.landmark(store, uid, "tomorrow", t)
    return {
        "show": bool(last) and away >= s["comebackDays"] and counts["n"] > 0,
        "daysAway": int(away), "lastActive": iso(last) if last else None,
        "open": counts["n"], "overdue": counts["od"],
        "suggestion": suggestion(store, uid, t),
        "freshStart": {"count": counts["od"], "to": to["at"], "label": to["label"]},
    }


def _moved(result: dict) -> dict:
    waiting = sum(1 for r in result["results"] if r.get("ok") and r.get("change"))
    return {"moved": result["ok"] - waiting, "waiting": waiting, "failed": result["failed"],
            "results": result["results"]}


def move_overdue(store: Store, user: dict, to: str, idem_key: str | None = None, when: datetime | None = None) -> dict:
    """Move every overdue task of the user to `to` (a landmark key or an ISO time), each through changes.py."""
    t = when or utcnow()
    at = recovery.landmark(store, user["id"], to, t)["at"] if not any(c.isdigit() for c in to) else to
    ids = _overdue_ids(store, user["id"], t)
    if not ids:
        return {"moved": 0, "waiting": 0, "failed": 0, "results": [], "to": at}
    got = bulk.apply(store, user, {"action": "reschedule", "ids": ids, "due": at,
                                   **({"idem_key": idem_key} if idem_key else {})})
    return {**_moved(got), "to": at}


def fresh_start(store: Store, user: dict, idem_key: str | None = None) -> dict:
    """Welcome back's Fresh start: every overdue task to tomorrow morning. Running it again changes nothing."""
    return move_overdue(store, user, "tomorrow", idem_key)


# --- nudges (the scheduler) --------------------------------------------------------------------------------

def nudge(store: Store, when: datetime | None = None) -> int:
    t = when or utcnow()
    sent = 0
    for u in store.all("SELECT id, last_active FROM users WHERE last_active IS NOT NULL AND last_active < ?",
                       iso(t - timedelta(days=1))):
        uid, last = u["id"], parse_time(u["last_active"])
        days = recovery.setting(store, uid, "nudgeDays")
        if not days or t - last < timedelta(days=days):
            continue
        if store.user_setting(uid, "lastNudgedFor") == u["last_active"]:
            continue  # one per absence
        row = store.user_setting(uid, "nudgesInARow", 0)
        since = store.user_setting(uid, "lastNudgedAt")
        if since and store.one("SELECT 1 FROM tasks WHERE user_id = ? AND done_at > ?", uid, since):
            row = 0  # something was finished since the last nudge
        if row >= MAX_NUDGES_IN_A_ROW:
            continue
        if goals.days_off(store, uid)(goals.local_today(store, uid, t)):
            continue
        tip = suggestion(store, uid, t)
        if not tip:
            continue
        task = tip["task"]
        thing = task["firstStep"] if tip["kind"] == "step" else f"a first step for “{task['title']}”"
        with store.tx():
            store.set_user_setting(uid, "lastNudgedFor", u["last_active"])
            store.set_user_setting(uid, "lastNudgedAt", iso(t))
            store.set_user_setting(uid, "nudgesInARow", row + 1)
        notify.send(store, uid, "Nothing is on fire", f"One small thing when you're ready: {thing}",
                    f"/#task-{task['id']}")
        sent += 1
    return sent


# --- the weekly fresh start ----------------------------------------------------------------------------------

def plan_week_start(store: Store, user_id: int, when: datetime | None = None) -> str:
    """The Monday of the week being planned: next week's from Friday on, else this week's."""
    d = goals.local_today(store, user_id, when)
    return (goals.monday(d) + timedelta(days=7 if d.weekday() >= 4 else 0)).isoformat()


def week_prompt(store: Store, when: datetime | None = None) -> int:
    """On the member's review day from 6pm (and on the first of the month), one "plan the week" notification."""
    t = when or utcnow()
    sent = 0
    for u in store.all("SELECT id FROM users"):
        uid = u["id"]
        day = recovery.setting(store, uid, "weeklyReviewDay")
        local = t.astimezone(goals.zone(store, uid))
        if local.hour < 18:
            continue
        weekly = day != "off" and goals.WEEKDAYS[local.weekday()] == day
        monthly = local.day == 1
        if not (weekly or monthly) or store.user_setting(uid, "weekPromptOn") == local.date().isoformat():
            continue
        store.set_user_setting(uid, "weekPromptOn", local.date().isoformat())
        notify.send(store, uid, "A fresh start for the week" if weekly else "A fresh start for the month",
                    "Pick up to three things, and when you'll do each.", "/#plan")
        sent += 1
    return sent


def focus(store: Store, user_id: int, when: datetime | None = None) -> dict | None:
    """This week's picks, if they are for the week being planned or the current one, with the tasks still open."""
    f = store.user_setting(user_id, "weekFocus")
    if not f:
        return None
    d = goals.local_today(store, user_id, when)
    if f.get("week") not in (goals.monday(d).isoformat(), plan_week_start(store, user_id, when)):
        return None
    ids = [i for i in f.get("taskIds", []) if store.one("SELECT 1 FROM tasks WHERE id = ? AND user_id = ?"
                                                       " AND status != 'archived'", i, user_id)]
    return {"week": f["week"], "taskIds": ids}


def week_plan(store: Store, user: dict, member: int | None = None, when: datetime | None = None) -> dict:
    uid = members.target(store, user, member)
    t = when or utcnow()
    rows = store.all("SELECT * FROM tasks WHERE user_id = ? AND status = 'open' ORDER BY due IS NULL, due, priority, id"
                     " LIMIT 40", uid)
    return {"week": plan_week_start(store, uid, t), "candidates": [tasks.to_dict(r) for r in rows],
            "overdue": len(_overdue_ids(store, uid, t)), "landmarks": recovery.landmarks(tasks.zone(store, uid), t),
            "focus": focus(store, uid, t), "maxFocus": MAX_FOCUS}


def save_week_plan(store: Store, user: dict, data: dict, when: datetime | None = None) -> dict:
    """{taskIds (up to 3), cues: {id: text}, moveOverdueTo: landmark key or ISO time (optional), idem_key}.
    Each cue is a normal edit (changes.py); the move is bulk.py's reschedule."""
    ids = data.get("taskIds") or []
    if not isinstance(ids, list) or len(ids) > MAX_FOCUS or not all(isinstance(i, int) and not isinstance(i, bool)
                                                                   for i in ids):
        raise TaskError(f"taskIds is a list of up to {MAX_FOCUS} task ids.")
    for i in ids:
        r = tasks.visible(store, user, i)
        if r["user_id"] != user["id"] or r["status"] != "open":
            raise TaskError(f"Task #{i} isn't an open task of yours.", 409)
    cues = data.get("cues") or {}
    if not isinstance(cues, dict):
        raise TaskError("cues is {task id: text}.")
    edited = 0
    for k, cue in cues.items():
        tid = int(k)
        r = tasks.visible(store, user, tid)
        if r["user_id"] != user["id"] or r["status"] != "open":
            raise TaskError(f"Task #{tid} isn't an open task of yours.", 409)
        if str(cue or "") != r["cue"]:
            changes.edit(store, user, tid, {"cue": cue})
            edited += 1
    week = plan_week_start(store, user["id"], when)
    store.set_user_setting(user["id"], "weekFocus", {"week": week, "taskIds": ids})
    moved = None
    if data.get("moveOverdueTo"):
        moved = move_overdue(store, user, str(data["moveOverdueTo"]), data.get("idem_key"), when)
    return {"focus": focus(store, user["id"], when), "cues": edited, "moved": moved}


# --- routes ------------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/comeback")
    def get_comeback(member: int | None = None, user: dict = Depends(current_user)):
        """Whether to show the welcome-back screen, and what's on it."""
        return comeback(store, user, member)

    @rt.post("/api/comeback/fresh-start")
    def post_fresh_start(idem_key: str | None = Body(None, embed=True), user: dict = Depends(current_user)):
        """Move every overdue task to tomorrow morning. {moved, waiting (for your reviewer), failed, to, results}."""
        return fresh_start(store, user, idem_key)

    @rt.post("/api/active")
    def post_active(user: dict = Depends(current_user)):
        """I'm here (the app was opened, or welcome-back's Not now)."""
        touch(store, user["id"])
        return {"lastActive": iso(last_active(store, user["id"]))}

    @rt.get("/api/week/plan")
    def get_week(member: int | None = None, user: dict = Depends(current_user)):
        return week_plan(store, user, member)

    @rt.post("/api/week/plan")
    def post_week(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """{taskIds, cues, moveOverdueTo, idem_key}: this week's (up to three) picks, their cues, and a fresh start."""
        return save_week_plan(store, user, data)

    return rt

