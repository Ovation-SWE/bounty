"""Reminders: when to nudge a member about one of their tasks. A task may have several.

Kinds:
    absolute   fire at `at`; with `repeat_min`, again every N minutes while the task stays open
    relative   fire `offset_min` minutes before the task's anchor: its `due`, or its `scheduled_at` once tasks
               have that column (read only if it exists, so this works before and after it is added)
    location   arrive at / leave a place (`lat`, `lng`, `radius_m`, `trigger`, `place_name`). Only the Android app
               fires these, with a geofence; the server never does. The app reports it with POST .../fired.

Each time reminder keeps `next_fire_at` (indexed): set on create, edit, snooze, fire and when the task's anchor
moves; NULL when nothing is left to fire. The scheduler reads only the rows whose time has come, and claims each
one with a conditional UPDATE before it notifies, so a tick that runs twice never sends twice.

A task without time reminders of its own still gets the member's default "due soon" reminder (the
`reminderMinutes` setting, 60 by default), exactly as before reminders existed. Adding an absolute or relative
reminder replaces that default for the task; a location reminder doesn't.

A reminder belongs to its task's member (`user_id`). They add, change, snooze and delete it; their reviewer can
read it. Nobody else sees it.
"""

import math
from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends

from . import members, notify, tasks
from .db import Store, iso, now as utcnow, parse_time, points

KINDS = ("absolute", "relative", "location")
ANCHORS = ("due", "scheduled")
TRIGGERS = ("arrive", "leave")
SNOOZE_MAX = 7 * 24 * 60
OFFSET_MAX = 365 * 24 * 60
FIRE_BATCH = 500
GEOFENCE_LIMIT = 100  # Android allows 100 geofences per app


class ReminderError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def to_dict(r) -> dict:
    keys = r.keys()
    d = {
        "id": r["id"], "taskId": r["task_id"], "userId": r["user_id"], "kind": r["kind"],
        "at": r["at"], "repeatMin": r["repeat_min"], "offsetMin": r["offset_min"], "anchor": r["anchor"],
        "lat": r["lat"], "lng": r["lng"], "radiusM": r["radius_m"], "trigger": r["transition"],
        "placeName": r["place_name"], "nextFireAt": r["next_fire_at"], "firedAt": r["fired_at"],
        "snoozedUntil": r["snoozed_until"], "created": r["created"],
    }
    if "task_title" in keys:
        d["task"] = {"id": r["task_id"], "title": r["task_title"], "status": r["task_status"], "due": r["task_due"]}
    return d


# --- when to fire ---------------------------------------------------------------------------------

def anchor_time(task, anchor: str | None) -> datetime | None:
    """The task time a relative reminder counts back from. `scheduled` is read only if tasks have that column."""
    col = "scheduled_at" if anchor == "scheduled" else "due"
    if col not in task.keys() or not task[col]:
        return None
    return parse_time(task[col])


def _next_repeat(at: datetime, every: int, after: datetime) -> datetime:
    """The first `at + k * every` strictly after `after`."""
    step = timedelta(minutes=every)
    if at > after:
        return at
    k = math.floor((after - at) / step) + 1
    return at + k * step


def next_fire(r, task, now: datetime, catch_up: bool = True) -> str | None:
    """When reminder `r` should next fire, given its task. None: nothing left to fire.

    `catch_up`: a relative reminder whose time has already passed while its anchor is still ahead fires at once
    (say "1 day before" on a task due in 3 hours), unless it has fired already.
    """
    kind = r["kind"]
    if kind == "location" or task["status"] != "open":
        return None
    if kind == "absolute":
        at = parse_time(r["at"])
        if at > now:
            return iso(at)
        return iso(_next_repeat(at, r["repeat_min"], now)) if r["repeat_min"] else None
    a = anchor_time(task, r["anchor"])
    if a is None:
        return None
    fire = a - timedelta(minutes=r["offset_min"] or 0)
    if fire > now:
        return iso(fire)
    if catch_up and a > now and not r["fired_at"]:
        return iso(now)
    return None


def _task(store: Store, task_id: int):
    return store.one("SELECT * FROM tasks WHERE id = ?", task_id)


def _arm(store: Store, reminder_id: int, now: datetime | None = None) -> None:
    r = store.one("SELECT * FROM reminders WHERE id = ?", reminder_id)
    store.run("UPDATE reminders SET next_fire_at = ? WHERE id = ?", next_fire(r, _task(store, r["task_id"]),
                                                                              now or utcnow()), reminder_id)


def retime_task(store: Store, task_id: int) -> None:
    """The task's due (or scheduled) time moved: re-arm its relative reminders. Called from tasks.update."""
    t = _task(store, task_id)
    if not t:
        return
    n = utcnow()
    for r in store.all("SELECT * FROM reminders WHERE task_id = ? AND kind = 'relative'", task_id):
        store.run("UPDATE reminders SET next_fire_at = ? WHERE id = ?", next_fire(r, t, n), r["id"])


def copy_to_next(store: Store, old, new_id: int) -> None:
    """The next round of a repeating task was made: give it the same reminders. Absolute ones move with the due
    time; relative and location ones are copied as they are. Called from tasks.spawn_next."""
    rows = store.all("SELECT * FROM reminders WHERE task_id = ?", old["id"])
    if not rows:
        return
    new = _task(store, new_id)
    shift = parse_time(new["due"]) - parse_time(old["due"]) if new["due"] and old["due"] else timedelta(0)
    n = utcnow()
    for r in rows:
        at = iso(parse_time(r["at"]) + shift) if r["at"] else None
        cur = store.run(
            "INSERT INTO reminders (user_id, task_id, kind, at, repeat_min, offset_min, anchor, lat, lng, radius_m,"
            " transition, place_name, created, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            new["user_id"], new_id, r["kind"], at, r["repeat_min"], r["offset_min"], r["anchor"], r["lat"], r["lng"],
            r["radius_m"], r["transition"], r["place_name"], iso(n), r["created_by"])
        _arm(store, cur.lastrowid, n)


# --- reading and writing --------------------------------------------------------------------------

def _int(v, name: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not lo <= v <= hi:
        raise ReminderError(f"{name} must be a whole number from {lo} to {hi}.")
    return int(v)


def _num(v, name: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ReminderError(f"{name} must be a number from {lo:g} to {hi:g}.")
    return float(v)


def _clean(data: dict, kind: str, task) -> dict:
    """Validated columns for a reminder of `kind` (every column of the other kinds is cleared)."""
    out = {"at": None, "repeat_min": None, "offset_min": None, "anchor": None, "lat": None, "lng": None,
           "radius_m": None, "transition": None, "place_name": None}
    if kind == "absolute":
        if not data.get("at"):
            raise ReminderError("An absolute reminder needs `at`, a time (ISO 8601).")
        try:
            out["at"] = iso(parse_time(str(data["at"])))
        except ValueError:
            raise ReminderError(f"Bad time {data['at']!r}; use ISO 8601, e.g. 2026-12-24T18:00:00+01:00.") from None
        if data.get("repeatMin") not in (None, 0):
            out["repeat_min"] = _int(data["repeatMin"], "repeatMin", 5, OFFSET_MAX)
    elif kind == "relative":
        out["offset_min"] = _int(data.get("offsetMin", 0), "offsetMin", 0, OFFSET_MAX)
        anchor = data.get("anchor") or "due"
        if anchor not in ANCHORS:
            raise ReminderError("anchor is 'due' or 'scheduled'.")
        if anchor == "scheduled" and "scheduled_at" not in task.keys():
            raise ReminderError("Tasks here have no scheduled time yet; use anchor 'due'.")
        out["anchor"] = anchor
    else:
        if data.get("lat") is None or data.get("lng") is None:
            raise ReminderError("A location reminder needs `lat` and `lng`.")
        out["lat"] = _num(data["lat"], "lat", -90, 90)
        out["lng"] = _num(data["lng"], "lng", -180, 180)
        out["radius_m"] = _int(data.get("radiusM", 150), "radiusM", 50, 50000)
        trigger = data.get("trigger") or "arrive"
        if trigger not in TRIGGERS:
            raise ReminderError("trigger is 'arrive' or 'leave'.")
        out["transition"] = trigger
        out["place_name"] = str(data.get("placeName") or "").strip()[:100]
    return out


def _own_task(store: Store, user: dict, task_id: int):
    """The task, if it is the user's own. Their reviewer may read its reminders but not change them."""
    t = tasks.visible(store, user, task_id)
    if t["user_id"] != user["id"]:
        raise ReminderError("Only the member whose task it is sets its reminders.", 403)
    return t


def _visible(store: Store, user: dict, reminder_id: int):
    r = store.one("SELECT * FROM reminders WHERE id = ?", reminder_id)
    if not r or not members.can_view(store, user, r["user_id"]):
        raise ReminderError(f"No reminder #{reminder_id}.", 404)
    return r


def _own(store: Store, user: dict, reminder_id: int):
    r = _visible(store, user, reminder_id)
    if r["user_id"] != user["id"]:
        raise ReminderError("Only the member whose task it is changes its reminders.", 403)
    return r


def for_task(store: Store, user: dict, task_id: int) -> list[dict]:
    t = tasks.visible(store, user, task_id)
    return [to_dict(r) for r in store.all("SELECT * FROM reminders WHERE task_id = ? AND user_id = ? ORDER BY id",
                                          task_id, t["user_id"])]


def list_reminders(store: Store, user_id: int, kind: str | None = None, all_: bool = False) -> list[dict]:
    """A member's reminders with their task's title; by default only those of open tasks."""
    sql = ("SELECT r.*, t.title AS task_title, t.status AS task_status, t.due AS task_due FROM reminders r"
           " JOIN tasks t ON t.id = r.task_id WHERE r.user_id = ?")
    args: list = [user_id]
    if kind:
        if kind not in KINDS:
            raise ReminderError("kind is absolute, relative or location.")
        sql += " AND r.kind = ?"
        args.append(kind)
    if not all_:
        sql += " AND t.status = 'open'"
    sql += " ORDER BY r.next_fire_at IS NULL, r.next_fire_at, r.id LIMIT 1000"
    return [to_dict(r) for r in store.all(sql, *args)]


def add(store: Store, user: dict, task_id: int, data: dict) -> dict:
    """Add a reminder to one of the user's own tasks. `idem_key` makes a retried add count once."""
    with store.tx():
        t = _own_task(store, user, task_id)
        key = data.get("idem_key")
        if key:
            old = store.one("SELECT * FROM reminders WHERE user_id = ? AND idem_key = ?", user["id"], str(key))
            if old:
                return to_dict(old)
        kind = data.get("kind")
        if kind not in KINDS:
            raise ReminderError("kind is absolute, relative or location.")
        if kind == "location" and store.one(
                "SELECT COUNT(*) AS n FROM reminders r JOIN tasks t ON t.id = r.task_id"
                " WHERE r.user_id = ? AND r.kind = 'location' AND t.status = 'open'", user["id"])["n"] >= GEOFENCE_LIMIT:
            raise ReminderError(f"Android watches at most {GEOFENCE_LIMIT} places; remove a location reminder first.", 409)
        if store.one("SELECT COUNT(*) AS n FROM reminders WHERE task_id = ?", task_id)["n"] >= 20:
            raise ReminderError("A task has at most 20 reminders.", 409)
        c = _clean(data, kind, t)
        cur = store.run(
            "INSERT INTO reminders (user_id, task_id, kind, at, repeat_min, offset_min, anchor, lat, lng, radius_m,"
            " transition, place_name, idem_key, created, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            t["user_id"], task_id, kind, *c.values(), str(key) if key else None, iso(), user["id"])
        _arm(store, cur.lastrowid)
        return to_dict(store.one("SELECT * FROM reminders WHERE id = ?", cur.lastrowid))


def update(store: Store, user: dict, reminder_id: int, data: dict) -> dict:
    """Change a reminder's fields (its kind stays). Re-arms it: an edited reminder may fire again."""
    with store.tx():
        r = _own(store, user, reminder_id)
        if data.get("kind", r["kind"]) != r["kind"]:
            raise ReminderError("A reminder's kind can't change; delete it and add another.")
        merged = {**{k: v for k, v in to_dict(r).items() if v is not None}, **data}
        c = _clean(merged, r["kind"], _task(store, r["task_id"]))
        store.run(f"UPDATE reminders SET {', '.join(f'{k} = ?' for k in c)}, fired_at = NULL, snoozed_until = NULL"
                  " WHERE id = ?", *c.values(), reminder_id)
        _arm(store, reminder_id)
        return to_dict(store.one("SELECT * FROM reminders WHERE id = ?", reminder_id))


def delete(store: Store, user: dict, reminder_id: int) -> None:
    _own(store, user, reminder_id)
    store.run("DELETE FROM reminders WHERE id = ?", reminder_id)


def snooze(store: Store, user: dict, reminder_id: int, minutes: int) -> dict:
    """Fire again in `minutes`, then carry on as before (a repeating reminder keeps its rhythm)."""
    minutes = _int(minutes, "minutes", 1, SNOOZE_MAX)
    with store.tx():
        r = _own(store, user, reminder_id)
        if r["kind"] == "location":
            raise ReminderError("Location reminders can't be snoozed; they fire when you get there.")
        until = iso(utcnow() + timedelta(minutes=minutes))
        store.run("UPDATE reminders SET snoozed_until = ?, next_fire_at = ? WHERE id = ?", until, until, reminder_id)
        from . import activity
        activity.record(store, r["user_id"], user["id"], "snoozed", r["task_id"], minutes=minutes)
        return to_dict(store.one("SELECT * FROM reminders WHERE id = ?", reminder_id))


def fired(store: Store, user: dict, reminder_id: int, at: str | None = None) -> dict:
    """The Android app fired a location reminder (and showed it). Recorded; nothing is sent from here."""
    with store.tx():
        r = _own(store, user, reminder_id)
        if r["kind"] != "location":
            raise ReminderError("Only location reminders are reported by a device; the server fires the others.")
        try:
            when = iso(parse_time(at)) if at else iso()
        except ValueError:
            raise ReminderError(f"Bad time {at!r}.") from None
        store.run("UPDATE reminders SET fired_at = ? WHERE id = ?", when, reminder_id)
        return to_dict(store.one("SELECT * FROM reminders WHERE id = ?", reminder_id))


# --- firing (the scheduler) -----------------------------------------------------------------------

def cue_line(task) -> str:
    """" When: after lunch at the desk. Smallest next step: open the doc." for a reminder body (or "")."""
    bits = []
    if task["cue"]:
        bits.append(f"When: {task['cue'].rstrip('.')}.")
    if task["first_step"]:
        bits.append(f"Smallest next step: {task['first_step'].rstrip('.')}.")
    return (" " + " ".join(bits)) if bits else ""


def _body(task, now: datetime) -> str:
    return _plain_body(task, now) + cue_line(task)


def _plain_body(task, now: datetime) -> str:
    worth = f"Worth {points(task['points']):g} points" + (f", -{points(task['penalty']):g} if missed." if task["penalty"]
                                                         else ".")
    if not task["due"]:
        return worth
    left = parse_time(task["due"]) - now
    if left.total_seconds() <= 0:
        return "Overdue. " + worth
    mins = max(1, round(left.total_seconds() / 60))
    when = f"{mins} min" if mins < 120 else f"{round(mins / 60)} h" if mins < 48 * 60 else f"{round(mins / 1440)} days"
    return f"Due in {when}. " + worth


def push_extra(task_id: int, reminder_id: int | None) -> dict:
    """What a reminder notification carries for its action buttons (web push: Complete, Snooze)."""
    return {"task": task_id, "reminder": reminder_id, "actions": ["done", "snooze10", "snooze60"]}


def task_url(task_id: int) -> str:
    return f"/#task-{task_id}"


def fire_due(store: Store, now: datetime) -> int:
    """Send every time reminder whose moment has come; returns how many were sent. Each row is claimed with a
    conditional UPDATE first, so running this twice (or two ticks at once) sends each reminder once."""
    sent = 0
    rows = store.all("SELECT * FROM reminders WHERE next_fire_at IS NOT NULL AND next_fire_at <= ?"
                     " ORDER BY next_fire_at LIMIT ?", iso(now), FIRE_BATCH)
    for r in rows:
        t = _task(store, r["task_id"])
        nxt = None
        if t and t["status"] == "open" and r["kind"] == "absolute" and r["repeat_min"]:
            nxt = iso(_next_repeat(parse_time(r["at"]), r["repeat_min"], now))
        with store.tx():
            claimed = store.run("UPDATE reminders SET next_fire_at = ?, fired_at = ?, snoozed_until = NULL"
                                " WHERE id = ? AND next_fire_at = ?", nxt, iso(now), r["id"], r["next_fire_at"])
        if claimed.rowcount != 1 or not t or t["status"] != "open":
            continue  # another tick took it, or the task is finished: nothing to say
        notify.send(store, r["user_id"], f"Reminder: {t['title']}", _body(t, now), task_url(t["id"]),
                    extra=push_extra(t["id"], r["id"]))
        sent += 1
    return sent


# --- routes ---------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/reminders")
    def list_(kind: str | None = None, all: bool = False, member: int | None = None,
              user: dict = Depends(current_user)):
        """Your reminders (or, with `member`, those of a member you review), soonest first, with each task's title.
        Only those of open tasks unless `all`. The Android app reads `kind=location` to set its geofences."""
        return list_reminders(store, members.target(store, user, member), kind, all)

    @rt.get("/api/tasks/{task_id}/reminders")
    def of_task(task_id: int, user: dict = Depends(current_user)):
        return for_task(store, user, task_id)

    @rt.post("/api/tasks/{task_id}/reminders")
    def add_(task_id: int, data: dict = Body(...), user: dict = Depends(current_user)):
        """{kind: absolute, at, repeatMin?} | {kind: relative, offsetMin, anchor?} |
        {kind: location, lat, lng, radiusM?, trigger?, placeName?}; plus an optional idem_key."""
        return add(store, user, task_id, data)

    @rt.patch("/api/reminders/{reminder_id}")
    def update_(reminder_id: int, data: dict = Body(...), user: dict = Depends(current_user)):
        return update(store, user, reminder_id, data)

    @rt.delete("/api/reminders/{reminder_id}")
    def delete_(reminder_id: int, user: dict = Depends(current_user)):
        delete(store, user, reminder_id)
        return {"ok": True}

    @rt.post("/api/reminders/{reminder_id}/snooze")
    def snooze_(reminder_id: int, minutes: int = Body(10, embed=True), user: dict = Depends(current_user)):
        return snooze(store, user, reminder_id, minutes)

    @rt.post("/api/reminders/{reminder_id}/fired")
    def fired_(reminder_id: int, at: str | None = Body(None, embed=True), user: dict = Depends(current_user)):
        return fired(store, user, reminder_id, at)

    return rt
