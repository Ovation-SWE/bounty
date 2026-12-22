"""Recovery after a lapse: the settings for pressure and recovery, the re-plan flow and the rescue window.

Built for someone who, when something goes wrong, tends to dismiss it and stop looking (docs/pressure-and-recovery-
spec.md). A lapse always has a cheap way back: one tap to re-plan, wording about the task and not the person.

Settings (each member's own, in user_settings; `GET/PUT /api/allowance/settings`, `bounty recovery`):
    softFail            true   overdue notices are soft ("It happens. Pick a new time, or make it smaller.") and offer
                               a re-plan button; false keeps the plain "Overdue: <title> / -5 points"
    showPenaltyInNotice true   say the points a penalty cost in that notice
    rescueHours         2      the rescue window: for N hours after a task's due time, re-planning it saves it: the
                               penalty is charged (and the failure recorded) at due + N instead of at due. 0 turns it off
    comebackDays, nudgeDays, weeklyReviewDay        P2: welcome-back screen, gentle nudge, weekly planning
    allowanceMode ... priceK                         P5: the daily allowance for apps (allowance.py)

The re-plan flow (`POST /api/tasks/{id}/replan`) moves the due time to a fresh-start landmark (this evening, tomorrow
morning, this weekend, next Monday, the first of next month) or any time, and takes the smallest next step and a cue
("when and where"). The due time goes through edits.py like any edit.
"""

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import edits, members, tasks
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


# One tap instead of a form: how hard a slip lands. Only the recovery keys; the allowance's own constants (still being
# tuned) are left as they are. Standard is the defaults.
PRESETS: dict[str, dict] = {
    "gentle": {"softFail": True, "showPenaltyInNotice": False, "rescueHours": 12, "comebackDays": 2, "nudgeDays": 2},
    "standard": {k: SETTINGS[k][0] for k in ("softFail", "showPenaltyInNotice", "rescueHours", "comebackDays",
                                             "nudgeDays")},
    "firm": {"softFail": False, "showPenaltyInNotice": True, "rescueHours": 0, "comebackDays": 4, "nudgeDays": 0},
}
PRESET_TEXT = {
    "gentle": "Soft notices without the penalty in them, 12 hours to re-plan a slipped task, a nudge after 2 days away.",
    "standard": "Soft notices, 2 hours to re-plan a slipped task, a nudge after 3 days away.",
    "firm": "Plain overdue notices, no rescue window: the penalty lands at the due time. No nudges.",
}


def preset_of(s: dict) -> str | None:
    """The preset `s` matches, or None (some keys set by hand)."""
    return next((name for name, p in PRESETS.items() if all(s.get(k) == v for k, v in p.items())), None)


def presets(store: Store, user_id: int) -> dict:
    return {"current": preset_of(settings(store, user_id)),
            "presets": [{"name": n, "text": PRESET_TEXT[n], "settings": p} for n, p in PRESETS.items()]}


def apply_preset(store: Store, user: dict, name: str) -> dict:
    if name not in PRESETS:
        raise SettingError(f"Unknown preset {name!r}: {', '.join(PRESETS)}.")
    update_settings(store, user, dict(PRESETS[name]))
    return presets(store, user["id"])


def settings(store: Store, user_id: int) -> dict:
    rows = {r["key"]: r["value"] for r in store.all(
        f"SELECT key, value FROM user_settings WHERE user_id = ? AND key IN ({', '.join('?' * len(SETTINGS))})",
        user_id, *SETTINGS)}
    import json
    return {k: json.loads(rows[k]) if k in rows else d for k, (d, _) in SETTINGS.items()}


def setting(store: Store, user_id: int, key: str):
    return store.user_setting(user_id, key, SETTINGS[key][0])


def update_settings(store: Store, user: dict, data: dict, member: int | None = None) -> dict:
    """Change your settings. null resets a key."""
    uid = members.target(store, user, member)
    if not isinstance(data, dict):
        raise SettingError("Send an object of settings.")
    clean = {}
    for k, v in data.items():
        if k not in SETTINGS:
            raise SettingError(f"Unknown setting {k!r}.")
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
            "rescueUntil": iso(parse_time(r["due"]) + timedelta(hours=n)) if r["due"] and n else None}


def replan(store: Store, user: dict, task_id: int, data: dict) -> dict:
    """{landmark | due, firstStep?, cue?}: a new time and, if given, the smallest next step and a cue. Returns
    {task, due}."""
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
    task = edits.edit(store, user, task_id, fields)
    from . import activity
    activity.record(store, r["user_id"], user["id"], "replanned", task_id, due=task["due"])
    return {"task": task, "due": fields.get("due")}


# --- routes ------------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/allowance/settings")
    def get_settings(member: int | None = None, user: dict = Depends(current_user)):
        """Your pressure and recovery settings. See recovery.py and allowance.py."""
        return settings(store, members.target(store, user, member))

    @rt.put("/api/allowance/settings")
    def put_settings(data: dict[str, Any] = Body(...), member: int | None = None, user: dict = Depends(current_user)):
        """Your settings ({key: value}, null resets one)."""
        update_settings(store, user, data, member)
        return settings(store, members.target(store, user, member))

    @rt.get("/api/allowance/presets")
    def get_presets(user: dict = Depends(current_user)):
        """Gentle, Standard, Firm: which one your settings match (`current`, null if none) and what each sets."""
        return presets(store, user["id"])

    @rt.put("/api/allowance/presets")
    def put_preset(name: str = Body(..., embed=True), user: dict = Depends(current_user)):
        """Set the recovery settings to a preset."""
        return apply_preset(store, user, name)

    @rt.get("/api/tasks/{task_id}/replan")
    def get_replan(task_id: int, user: dict = Depends(current_user)):
        """The fresh-start landmarks for this task, and whether it's in its rescue window."""
        return replan_options(store, user, task_id)

    @rt.post("/api/tasks/{task_id}/replan")
    def post_replan(task_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return replan(store, user, task_id, data)

    return rt
