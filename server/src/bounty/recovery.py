"""Recovery after a lapse: the settings for pressure and recovery, the re-plan flow and the rescue window.

Built for someone who, when something goes wrong, tends to dismiss it and stop looking (docs/pressure-and-recovery-
spec.md). A lapse always has a cheap way back: one tap to re-plan, wording about the task and not the person.

Settings (each member's own, in user_settings; `GET/PUT /api/allowance/settings`, `bounty recovery`):
    softFail            true   overdue notices are soft ("It happens. Pick a new time, or make it smaller.") and offer
                               a re-plan button; false keeps the plain "Overdue: <title> / -5 points"
    showPenaltyInNotice true   say the points a penalty cost in that notice
    rescueHours         2      the rescue window: for N hours after a task's due time, re-planning it isn't easing a
                               penalty (no change request), and the penalty is charged at due + N instead of at due.
                               0 turns it off. Only the reviewer sets it when the member has one (it weakens penalties)
    comebackDays, nudgeDays, weeklyReviewDay        P2: welcome-back screen, gentle nudge, weekly planning
    allowanceMode ... priceK                         P5: the daily allowance for apps (allowance.py)

The re-plan flow (`POST /api/tasks/{id}/replan`) moves the due time to a fresh-start landmark (this evening, tomorrow
morning, this weekend, next Monday, the first of next month) or any time, and takes the smallest next step and a cue
("when and where"). The due time goes through changes.py like any edit: with a reviewer and outside the rescue window,
moving it later is a change request, and the answer says so.
"""

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import changes, members, tasks
from .db import Store, iso, now as utcnow, parse_time
from .tasks import TaskError

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class SettingError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _bool(v, k):
    if not isinstance(v, bool):
        raise SettingError(f"{k} is true or false.")
    return v


def _int(lo, hi):
    def check(v, k):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not lo <= v <= hi:
            raise SettingError(f"{k} is a whole number from {lo} to {hi}.")
        return int(v)
    return check


def _num(lo, hi):
    def check(v, k):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise SettingError(f"{k} is a number from {lo} to {hi}.")
        return float(v)
    return check


def _window(v, k):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", str(v or "").strip())
    if not m or int(m[1]) > 23 or int(m[3]) > 24 or int(m[2]) > 59 or int(m[4]) > 59:
        raise SettingError(f"{k} looks like 08:00-22:00.")
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    if b <= a:
        raise SettingError(f"{k} has to end after it starts (08:00-22:00).")
    return f"{int(m[1]):02d}:{m[2]}-{int(m[3]):02d}:{m[4]}"


def _review_day(v, k):
    v = str(v or "").lower()[:3]
    if v not in (*WEEKDAYS, "off"):
        raise SettingError(f"{k} is a weekday (mon..sun) or off.")
    return v


# key: (default, check). The defaults of the DECISION items are the user's choices (README, "Pressure and recovery").
SETTINGS: dict[str, tuple[Any, Callable]] = {
    "softFail": (True, _bool),
    "showPenaltyInNotice": (True, _bool),
    "rescueHours": (2, _int(0, 72)),
    "comebackDays": (2, _int(1, 60)),
    "nudgeDays": (3, _int(0, 60)),
    "weeklyReviewDay": ("sun", _review_day),
    "allowanceMode": (False, _bool),
    "allowanceDefaultMin": (120, _int(5, 1440)),
    "allowanceFloorMin": (20, _int(0, 1440)),
    "focusMinPerDay": (240, _int(0, 1440)),
    "workWindow": ("08:00-22:00", _window),
    "maxDropPerDay": (0.25, _num(0, 1)),
    "reliefRate": (1.0, _num(0, 5)),
    "reliefCapMin": (30, _int(0, 600)),
    "defaultEffortMin": (30, _int(1, 1440)),
    "horizonDays": (60, _int(1, 365)),
    "curve": (1.0, _num(0.25, 4)),
    "gateOnDebt": (False, _bool),
    "pointsExtend": (True, _bool),
    "priceK": (1.0, _num(0, 10)),
}
REVIEWER_ONLY = {"rescueHours"}  # weakens penalties: the reviewer's to set when there is one


def settings(store: Store, user_id: int) -> dict:
    rows = {r["key"]: r["value"] for r in store.all(
        f"SELECT key, value FROM user_settings WHERE user_id = ? AND key IN ({', '.join('?' * len(SETTINGS))})",
        user_id, *SETTINGS)}
    import json
    return {k: json.loads(rows[k]) if k in rows else d for k, (d, _) in SETTINGS.items()}


def setting(store: Store, user_id: int, key: str):
    return store.user_setting(user_id, key, SETTINGS[key][0])


def update_settings(store: Store, user: dict, data: dict, member: int | None = None) -> dict:
    """Change your settings, or (as their reviewer, with `member`) a member's rescueHours. null resets a key."""
    uid = members.target(store, user, member)
    if not isinstance(data, dict):
        raise SettingError("Send an object of settings.")
    clean = {}
    for k, v in data.items():
        if k not in SETTINGS:
            raise SettingError(f"Unknown setting {k!r}.")
        if uid != user["id"] and k not in REVIEWER_ONLY:
            raise SettingError(f"{k} is the member's own to set.", 403)
        if k in REVIEWER_ONLY and uid == user["id"] and members.has_reviewer(store, uid):
            raise SettingError(f"Your reviewer sets {k}: it changes when penalties are charged.", 403)
        clean[k] = None if v is None else SETTINGS[k][1](v, k)
    s = {**settings(store, uid), **{k: v for k, v in clean.items() if v is not None}}
    if s["allowanceFloorMin"] > s["allowanceDefaultMin"]:
        raise SettingError("allowanceFloorMin can't be more than allowanceDefaultMin.")
    with store.tx():
        for k, v in clean.items():
            store.set_user_setting(uid, k, v)
    return settings(store, uid)


# --- fresh-start landmarks ---------------------------------------------------------------------------------

def landmarks(tz, when: datetime | None = None) -> list[dict]:
    """The re-plan choices, soonest first: this evening (until 6pm), tomorrow morning, this weekend, next Monday,
    the first of next month. Times are local; `at` is stored-format UTC."""
    tz = tz or UTC
    now = (when or utcnow()).astimezone(tz)
    d = now.date()
    at = lambda day, hh: datetime.combine(day, time(hh), tzinfo=tz)  # noqa: E731
    out = []
    if now.hour < 18:
        out.append(("evening", "This evening", at(d, 19)))
    out.append(("tomorrow", "Tomorrow morning", at(d + timedelta(days=1), 9)))
    weekday = d.weekday() < 5
    sat = d + timedelta(days=5 - d.weekday() if weekday else 12 - d.weekday())
    out.append(("weekend", "This weekend" if weekday else "Next weekend", at(sat, 10)))
    out.append(("monday", "Next Monday", at(d + timedelta(days=7 - d.weekday()), 9)))
    first = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    out.append(("month", "First of next month", at(first, 9)))
    return [{"key": k, "label": label, "at": iso(t)} for k, label, t in out if t > now]


def landmark(store: Store, user_id: int, key: str, when: datetime | None = None) -> dict:
    for m in landmarks(tasks.zone(store, user_id), when):
        if m["key"] == key:
            return m
    raise TaskError(f"No landmark {key!r}: one of {', '.join(m['key'] for m in landmarks(tasks.zone(store, user_id), when))}.")


# --- the rescue window -------------------------------------------------------------------------------------

def rescue_hours(store: Store, user_id: int) -> int:
    return setting(store, user_id, "rescueHours")


def in_rescue(store: Store, r, when: datetime | None = None) -> bool:
    """Is task row `r` overdue, its penalty not yet charged, and inside its member's rescue window?"""
    if r["status"] != "open" or not r["due"] or r["penalized"]:
        return False
    n = rescue_hours(store, r["user_id"])
    t = when or utcnow()
    due = parse_time(r["due"])
    return bool(n) and due <= t < due + timedelta(hours=n)


# --- re-plan -----------------------------------------------------------------------------------------------

def replan_options(store: Store, user: dict, task_id: int) -> dict:
    r = tasks.visible(store, user, task_id)
    n = rescue_hours(store, r["user_id"])
    return {"task": tasks.to_dict(r), "landmarks": landmarks(tasks.zone(store, r["user_id"])),
            "rescue": in_rescue(store, r), "rescueHours": n,
            "rescueUntil": iso(parse_time(r["due"]) + timedelta(hours=n)) if r["due"] and n else None,
            "needsReviewer": changes.gated(store, user, r) and not in_rescue(store, r)}


def replan(store: Store, user: dict, task_id: int, data: dict) -> dict:
    """{landmark | due, firstStep?, cue?}: a new time and, if given, the smallest next step and a cue. Returns
    {task, change, due}; `change` is the request to the reviewer when the new time has to wait for them."""
    r = tasks.visible(store, user, task_id)
    if r["user_id"] != user["id"]:
        raise TaskError("Only the member whose task it is re-plans it.", 403)
    fields: dict = {}
    if data.get("landmark"):
        fields["due"] = landmark(store, r["user_id"], str(data["landmark"]))["at"]
    elif "due" in data:
        fields["due"] = data["due"]
    for k in ("firstStep", "cue"):
        if k in data and data[k] is not None:
            fields[k] = data[k]
    if not fields:
        raise TaskError("Say when (landmark or due), or give a first step or a cue.")
    if fields.get("due") and parse_time(tasks._when(fields["due"], "due time")) <= utcnow():
        raise TaskError("Pick a time that hasn't passed yet.")
    task, change = changes.edit(store, user, task_id, fields)
    from . import activity
    activity.record(store, r["user_id"], user["id"], "replanned", task_id, due=task["due"],
                    waiting=bool(change) or None)
    return {"task": task, "change": change, "due": fields.get("due")}


# --- routes ------------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/allowance/settings")
    def get_settings(member: int | None = None, user: dict = Depends(current_user)):
        """Pressure and recovery settings: yours, or (reviewer) a member's. See recovery.py and allowance.py."""
        uid = members.target(store, user, member)
        return {**settings(store, uid), "canSetRescue": uid != user["id"] or not members.has_reviewer(store, uid)}

    @rt.put("/api/allowance/settings")
    def put_settings(data: dict[str, Any] = Body(...), member: int | None = None, user: dict = Depends(current_user)):
        """Your settings ({key: value}, null resets one); a reviewer sets a member's rescueHours with `member`."""
        uid = members.target(store, user, member)
        update_settings(store, user, data, member)
        return {**settings(store, uid), "canSetRescue": uid != user["id"] or not members.has_reviewer(store, uid)}

    @rt.get("/api/tasks/{task_id}/replan")
    def get_replan(task_id: int, user: dict = Depends(current_user)):
        """The fresh-start landmarks for this task, whether it's in its rescue window, and whether a later time
        would wait for the reviewer."""
        return replan_options(store, user, task_id)

    @rt.post("/api/tasks/{task_id}/replan")
    def post_replan(task_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return replan(store, user, task_id, data)

    return rt
