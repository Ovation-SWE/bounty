"""The daily allowance (pressure and recovery, P5): minutes a day of the member's paired apps, set by how tight their
deadlines are (pressure.py), in one shared pool across all apps. Off until the member turns on `allowanceMode`.

    GET  /api/allowance            today: budget, bonus, used, remaining, load, why (binding), forecast, pause
    GET  /api/allowance/usage      what apps reported
    POST /api/pause {days, note}   a hard week: the full allowance and no capacity for up to 14 days in any 30
    DELETE /api/pause              end it
    GET  /api/v1/allowance         for apps: budget, used, remaining, band, a generic message (never task titles),
                                   validUntil, gate {allow, reason, paid}, priceFactor
    POST /api/v1/usage             {item, seconds, at, idem_key, session?} or {usage: [...]}: always accepted

Budget rules. The first read of a local day sets its budget from the pressure model. Within the day it only rises (a
completion or a session lowers the load; the higher figure is kept), never falls. Across days it falls by at most
`maxDropPerDay` of the last budget, and never below the floor. A paused day is the full allowance. A finished work
session gives minutes back at once (`relieve`, up to `reliefCapMin` a day).

The gate. With the allowance on: allowed while minutes remain. Once they're used, `pointsExtend` lets the member buy
more with points while their balance is above 0 (`paid`; the app charges its own price times `priceFactor`, which
rises with pressure, through the usual spend). Debt doesn't lock apps unless `gateOnDebt`. With the allowance off the
gate is the old one: balance above 0. Usage and pauses never touch the ledger.
"""

import json
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import goals, ledger, members, notify, pressure, recovery
from .db import Store, iso, now as utcnow, parse_time

PAUSE_MAX, PAUSE_WINDOW = 14, 30
MAX_USAGE_BATCH = 500
MAX_SECONDS = 24 * 3600
HEADS_UP_DROP = 0.30
HEADS_UP_DAYS = 7


class AllowanceError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- the member's calendar and work ---------------------------------------------------------------------

def _pause_rows(store: Store, uid: int) -> list:
    return store.all("SELECT * FROM pauses WHERE user_id = ? ORDER BY first_day", uid)


def _paused(rows) -> Callable[[date], bool]:
    ranges = [(date.fromisoformat(r["first_day"]), date.fromisoformat(r["last_day"])) for r in rows]
    return lambda d: any(a <= d <= b for a, b in ranges)


def calendar(store: Store, uid: int) -> pressure.Calendar:
    return pressure.Calendar(goals.zone(store, uid), goals.days_off(store, uid), _paused(_pause_rows(store, uid)))


def open_tasks(store: Store, uid: int) -> list[dict]:
    """The member's open tasks in the shape pressure.items_of reads. Done sub-tasks still make their parent a parent."""
    rows = store.all(
        "SELECT t.id, t.title, t.parent_id, t.effort_min, t.duration_min, t.worked_min, t.due, t.priority, t.created,"
        " EXISTS (SELECT 1 FROM tasks k WHERE k.parent_id = t.id AND k.status != 'deleted') AS kids"
        " FROM tasks t WHERE t.user_id = ? AND t.status = 'open'", uid)
    return [{"id": r["id"], "title": r["title"], "parentId": r["parent_id"], "effort": r["effort_min"],
             "durationMin": r["duration_min"], "workedMin": r["worked_min"],
             "due": parse_time(r["due"]) if r["due"] else None, "priority": r["priority"],
             "created": parse_time(r["created"]), "hasChildren": bool(r["kids"])} for r in rows]


def model(store: Store, uid: int, when: datetime | None = None, forecast: bool = True) -> dict:
    """The pressure model's answer for this member now (pure compute over their tasks, settings and calendar)."""
    t = when or utcnow()

    def make() -> dict:
        s = recovery.settings(store, uid)
        return pressure.compute(pressure.items_of(open_tasks(store, uid), s), s, t, calendar(store, uid),
                                forecast=forecast)

    # Every summary asks for this. It moves with the data and the clock, so between writes it's worked out once a minute.
    return store.keep(("pressure", uid, forecast, int(t.timestamp()) // 60), make)


# --- today's budget -----------------------------------------------------------------------------------------

def _snapshot(m: dict) -> str:
    b = m.get("binding") or {}
    return json.dumps({"load": m["load"], "allowanceMin": m["allowanceMin"], "ramp": m["undatedRamp"],
                       "deadline": b.get("deadline"), "demandMin": b.get("demandMin"), "capacityMin": b.get("capacityMin"),
                       "items": [[i["taskId"], i["minutes"]] for i in b.get("items", [])]})


def today(store: Store, uid: int, when: datetime | None = None, forecast: bool = False) -> tuple[Any, dict]:
    """Today's allowance_days row (made or raised now) and the model behind it."""
    t = when or utcnow()
    s = recovery.settings(store, uid)
    day = t.astimezone(goals.zone(store, uid)).date().isoformat()
    m = model(store, uid, t, forecast)
    raw = m["allowanceMin"]
    row = store.one("SELECT * FROM allowance_days WHERE user_id = ? AND day = ?", uid, day)
    if row is not None and raw <= row["budget_min"]:  # nothing to write, as on nearly every read
        return row, m
    with store.tx():
        row = store.one("SELECT * FROM allowance_days WHERE user_id = ? AND day = ?", uid, day)
        if row is None:
            prev = store.one("SELECT budget_min FROM allowance_days WHERE user_id = ? AND day < ? ORDER BY day DESC LIMIT 1",
                             uid, day)
            budget = raw
            if prev and not m["paused"]:
                budget = max(budget, int(prev["budget_min"] * (1 - s["maxDropPerDay"]) + 0.5))
            budget = min(max(budget, s["allowanceFloorMin"]), s["allowanceDefaultMin"])
            store.run("INSERT INTO allowance_days (user_id, day, budget_min, load, snapshot, computed_at)"
                      " VALUES (?, ?, ?, ?, ?, ?)", uid, day, budget, m["load"], _snapshot(m), iso(t))
        elif raw > row["budget_min"]:
            store.run("UPDATE allowance_days SET budget_min = ?, load = ?, snapshot = ?, computed_at = ?"
                      " WHERE user_id = ? AND day = ?", raw, m["load"], _snapshot(m), iso(t), uid, day)
        row = store.one("SELECT * FROM allowance_days WHERE user_id = ? AND day = ?", uid, day)
    return row, m


def used_min(store: Store, uid: int, day: str) -> int:
    r = store.one("SELECT COALESCE(SUM(seconds), 0) AS s FROM usage WHERE user_id = ? AND day = ? AND free = 0", uid, day)
    return int(r["s"] // 60)


def _next_midnight(t: datetime, tz) -> datetime:
    return datetime.combine(t.astimezone(tz).date() + timedelta(days=1), time(0), tzinfo=tz)


def _pause_now(store: Store, uid: int, day: str):
    return store.one("SELECT * FROM pauses WHERE user_id = ? AND first_day <= ? AND last_day >= ? ORDER BY last_day DESC",
                     uid, day, day)


def state(store: Store, uid: int, when: datetime | None = None, forecast: bool = True) -> dict:
    """GET /api/allowance."""
    t = when or utcnow()
    s = recovery.settings(store, uid)
    row, m = today(store, uid, t, forecast)
    used = used_min(store, uid, row["day"])
    total = row["budget_min"] + row["bonus_min"]
    pause = _pause_now(store, uid, row["day"])
    tz = goals.zone(store, uid)
    b = m.get("binding")
    return {
        "enabled": s["allowanceMode"], "day": row["day"], "budgetMin": row["budget_min"], "bonusMin": row["bonus_min"],
        "usedMin": used, "remainingMin": max(0, total - used), "floorMin": s["allowanceFloorMin"],
        "defaultMin": s["allowanceDefaultMin"], "load": m["load"], "band": band(row["budget_min"], s, m["paused"]),
        "binding": b["items"] if b else [], "bindingDeadline": b["deadline"] if b else None,
        "bindingOverdue": bool(b and b["overdue"]), "demandMin": b["demandMin"] if b else 0,
        "capacityMin": b["capacityMin"] if b else 0, "forecast": m.get("forecast", []),
        "pausedUntil": pause["last_day"] if pause else None, "reliefCapMin": s["reliefCapMin"],
        "nextChangeAt": iso(_next_midnight(t, tz)),
    }


def band(budget: int, s: dict, paused: bool = False) -> str:
    if paused:
        return "open"
    floor, default = s["allowanceFloorMin"], s["allowanceDefaultMin"]
    if budget <= floor:
        return "floor"
    return "tight" if budget < default - 0.25 * (default - floor) else "open"


def relieve(store: Store, user_id: int, minutes: int, when: datetime | None = None) -> int:
    """A finished work session gives time back today: minutes * reliefRate, up to reliefCapMin a day. Returns it."""
    s = recovery.settings(store, user_id)
    if not s["allowanceMode"] or minutes < 1:
        return 0
    row, _ = today(store, user_id, when)
    give = max(0, min(int(minutes * s["reliefRate"]), s["reliefCapMin"] - row["bonus_min"]))
    if give:
        store.run("UPDATE allowance_days SET bonus_min = bonus_min + ? WHERE user_id = ? AND day = ?",
                  give, user_id, row["day"])
    return give


# --- pauses (a hard week) -----------------------------------------------------------------------------------

def _pause(r) -> dict:
    return {"id": r["id"], "first": r["first_day"], "last": r["last_day"], "note": r["note"], "created": r["created"]}


def pauses(store: Store, uid: int) -> list[dict]:
    return [_pause(r) for r in _pause_rows(store, uid)]


def pause(store: Store, user: dict, days: int = 7, note: str = "", when: datetime | None = None) -> dict:
    """Pause from today for `days`: the full allowance, no capacity counted, at most 14 days in any 30. Penalties and
    the ledger are untouched."""
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= PAUSE_MAX:
        raise AllowanceError(f"A pause is 1 to {PAUSE_MAX} days.")
    uid = user["id"]
    first = goals.local_today(store, uid, when)
    last = first + timedelta(days=days - 1)
    if _pause_now(store, uid, first.isoformat()):
        raise AllowanceError("A pause is already going on. End it first (DELETE /api/pause), then start a new one.", 409)
    taken = {first + timedelta(days=i) for i in range(days)}
    for r in _pause_rows(store, uid):
        a, b = date.fromisoformat(r["first_day"]), date.fromisoformat(r["last_day"])
        taken |= {a + timedelta(days=i) for i in range((b - a).days + 1)}
    for i in range(-PAUSE_WINDOW + 1, days):
        start = first + timedelta(days=i)
        if sum(1 for d in taken if start <= d < start + timedelta(days=PAUSE_WINDOW)) > PAUSE_MAX:
            raise AllowanceError(f"Pauses add up to at most {PAUSE_MAX} days in any {PAUSE_WINDOW}.", 409)
    with store.tx():
        cur = store.run("INSERT INTO pauses (user_id, first_day, last_day, note, created) VALUES (?, ?, ?, ?, ?)",
                        uid, first.isoformat(), last.isoformat(), str(note or "")[:200], iso(when))
    today(store, uid, when)  # a paused day is the full allowance, and the budget only rises within a day: at once
    return {**_pause(store.one("SELECT * FROM pauses WHERE id = ?", cur.lastrowid)), "pauses": pauses(store, uid)}


def end_pause(store: Store, user: dict, when: datetime | None = None) -> dict:
    """End the pause going on now (yesterday becomes its last day; one that started today goes)."""
    uid = user["id"]
    d = goals.local_today(store, uid, when)
    ended = 0
    with store.tx():
        for r in store.all("SELECT * FROM pauses WHERE user_id = ? AND first_day <= ? AND last_day >= ?",
                           uid, d.isoformat(), d.isoformat()):
            if r["first_day"] >= d.isoformat():
                store.run("DELETE FROM pauses WHERE id = ?", r["id"])
            else:
                store.run("UPDATE pauses SET last_day = ? WHERE id = ?", (d - timedelta(days=1)).isoformat(), r["id"])
            ended += 1
    return {"ended": ended, "pauses": pauses(store, uid)}


# --- usage (what apps report) -------------------------------------------------------------------------------

def free_session(store: Store, uid: int, app_id: int | None, item: str, session: str | None, at: datetime) -> bool:
    """Does this usage fall in a temptation bundle's free window?"""
    from . import bundles
    return bundles.is_free(store, uid, app_id, item, session, at)


def report(store: Store, app: dict, usage: list[dict]) -> dict:
    """Record usage. Always accepted (it has already happened); idempotent on idem_key."""
    if len(usage) > MAX_USAGE_BATCH:
        raise AllowanceError(f"Send at most {MAX_USAGE_BATCH} usage reports at a time.")
    uid = app["userId"]
    tz = goals.zone(store, uid)
    recorded = 0
    with store.tx():
        for u in usage:
            if not isinstance(u, dict):
                raise AllowanceError("Each usage report is an object.")
            secs = u.get("seconds")
            if isinstance(secs, bool) or not isinstance(secs, (int, float)) or not 0 < secs <= MAX_SECONDS:
                raise AllowanceError("Each usage report needs seconds, from 1 to 86400.")
            key = str(u.get("idem_key") or u.get("idemKey") or "")
            if not key:
                raise AllowanceError("Each usage report needs an idem_key so retries count once.")
            try:
                at = parse_time(u["at"]) if u.get("at") else utcnow()
            except (ValueError, TypeError):
                raise AllowanceError(f"Bad time {u.get('at')!r}; use ISO 8601.") from None
            item = str(u.get("item") or "")[:200]
            session = str(u["session"])[:100] if u.get("session") else None
            free = free_session(store, uid, app["id"], item, session, at)
            cur = store.run("INSERT INTO usage (user_id, app_id, item, seconds, at, day, idem_key, session, free)"
                            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(idem_key) DO NOTHING",
                            uid, app["id"], item, int(round(secs)), iso(at), at.astimezone(tz).date().isoformat(),
                            f"app{app['id']}:{key}", session, int(free))
            recorded += cur.rowcount
    return {"recorded": recorded, **for_app(store, app)}


def usage_list(store: Store, uid: int, day: str | None = None, limit: int = 200) -> list[dict]:
    sql, args = ("SELECT u.*, a.name AS app_name FROM usage u LEFT JOIN apps a ON a.id = u.app_id"
                 " WHERE u.user_id = ?"), [uid]
    if day:
        sql += " AND u.day = ?"
        args.append(day)
    sql += " ORDER BY u.at DESC, u.id DESC LIMIT ?"
    args.append(max(1, min(limit, 1000)))
    return [{"id": r["id"], "app": {"id": r["app_id"], "name": r["app_name"]} if r["app_id"] else None,
             "item": r["item"], "seconds": r["seconds"], "at": r["at"], "day": r["day"], "session": r["session"],
             "free": bool(r["free"])} for r in store.all(sql, *args)]


# --- what apps see ------------------------------------------------------------------------------------------

def gate(s: dict, remaining: int, balance: float) -> dict:
    if not s["allowanceMode"]:
        return {"allow": balance > 0, "reason": "points" if balance > 0 else "noPoints", "paid": True}
    if s["gateOnDebt"] and balance <= 0:
        return {"allow": False, "reason": "debt", "paid": False}
    if remaining > 0:
        return {"allow": True, "reason": "allowance", "paid": False}
    if s["pointsExtend"] and balance > 0:
        return {"allow": True, "reason": "points", "paid": True}
    return {"allow": False, "reason": "allowanceUsed", "paid": False}


def _message(st: dict) -> str:
    """Generic on purpose: apps never learn what the member is working on."""
    if st["pausedUntil"]:
        return "Paused: a hard week. The full allowance."
    n = len(st["binding"])
    if st["band"] == "floor":
        return "At the floor: deadlines are close. A short work session gives time back."
    if st["band"] == "tight":
        return f"Tightening: {n} task{'s' if n != 1 else ''} due soon." if n else "Tightening."
    return "Open: nothing pressing."


def for_app(store: Store, app: dict, when: datetime | None = None) -> dict:
    """GET /api/v1/allowance: today's shared pool, without task titles."""
    t = when or utcnow()
    uid = app["userId"]
    s = recovery.settings(store, uid)
    st = state(store, uid, t, forecast=False)
    balance = ledger.balance(store, uid)
    out = {"enabled": s["allowanceMode"], "day": st["day"], "budgetMin": st["budgetMin"] + st["bonusMin"],
           "usedMin": st["usedMin"], "remainingMin": st["remainingMin"], "band": st["band"],
           "message": _message(st), "validUntil": st["nextChangeAt"],
           "gate": gate(s, st["remainingMin"], balance), "bundles": bundles_now(store, uid, app, t)}
    if s["pointsExtend"]:
        out["priceFactor"] = round(1 + s["priceK"] * st["load"], 2)
    return out


def bundles_now(store: Store, uid: int, app: dict, when: datetime) -> list[dict]:
    """Free windows open now for this app (temptation bundles)."""
    from . import bundles
    return bundles.open_now(store, uid, app["id"], when)


def can_spend(store: Store, uid: int, balance: float) -> bool:
    """The wallet's canSpend: with the allowance on it follows the gate, so older apps obey it too."""
    s = recovery.settings(store, uid)
    if not s["allowanceMode"]:
        return balance > 0
    row, _ = today(store, uid, forecast=False)
    remaining = row["budget_min"] + row["bonus_min"] - used_min(store, uid, row["day"])
    return gate(s, remaining, balance)["allow"]


def app_wallet(store: Store, uid: int) -> dict:
    w = ledger.wallet(store, uid)
    return {**w, "canSpend": can_spend(store, uid, w["balance"])}


def summary(store: Store, uid: int) -> dict | None:
    """For /api/summary: only when the allowance is on."""
    if not recovery.setting(store, uid, "allowanceMode"):
        return None
    s = recovery.settings(store, uid)
    row, m = today(store, uid, forecast=False)
    used = used_min(store, uid, row["day"])
    return {"remainingMin": max(0, row["budget_min"] + row["bonus_min"] - used), "load": m["load"],
            "band": band(row["budget_min"], s, m["paused"])}


# --- the heads-up (scheduler) -------------------------------------------------------------------------------

def heads_up(store: Store, when: datetime | None = None) -> int:
    """Tell a member once per binding deadline when the forecast falls 30% or more within a week."""
    t = when or utcnow()
    sent = 0
    last_run = store.__dict__.setdefault("heads_up_at", {})
    for r in store.all("SELECT user_id FROM user_settings WHERE key = 'allowanceMode' AND value = 'true'"):
        uid = r["user_id"]
        if uid in last_run and t - last_run[uid] < timedelta(hours=1):
            continue
        last_run[uid] = t
        row, m = today(store, uid, t, forecast=True)
        base = row["budget_min"]
        for f in m["forecast"]:
            if f["inDays"] > HEADS_UP_DAYS or not f["because"]:
                continue
            if f["allowanceMin"] <= base * (1 - HEADS_UP_DROP):
                fm = model(store, uid, t + timedelta(days=f["inDays"]), forecast=False)
                deadline = fm["binding"]["deadline"] if fm["binding"] else None
                if deadline and store.user_setting(uid, "headsUpFor") != deadline:
                    store.set_user_setting(uid, "headsUpFor", deadline)
                    day = (t + timedelta(days=f["inDays"])).astimezone(goals.zone(store, uid)).strftime("%A")
                    task = f["because"]
                    notify.send(store, uid, f"Things get tighter from {day}: {task['title']}",
                                "What gives time back: a 5-minute start on it now.", f"/#task-{task['taskId']}")
                    sent += 1
                break
    return sent


# --- routes -------------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable, current_app: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/allowance")
    def get_allowance(member: int | None = None, user: dict = Depends(current_user)):
        """Today's allowance and why."""
        return state(store, members.target(store, user, member))

    @rt.get("/api/allowance/usage")
    def get_usage(member: int | None = None, day: str | None = None, limit: int = 200,
                  user: dict = Depends(current_user)):
        return usage_list(store, members.target(store, user, member), day, limit)

    @rt.get("/api/pause")
    def get_pauses(member: int | None = None, user: dict = Depends(current_user)):
        return pauses(store, members.target(store, user, member))

    @rt.post("/api/pause")
    def post_pause(days: int = Body(7, embed=True), note: str = Body("", embed=True),
                   user: dict = Depends(current_user)):
        """A hard week: from today, up to 14 days in any 30."""
        return pause(store, user, days, note)

    @rt.delete("/api/pause")
    def delete_pause(user: dict = Depends(current_user)):
        return end_pause(store, user)

    @rt.get("/api/v1/allowance")
    def v1_allowance(app_: dict = Depends(current_app)):
        """Today's shared pool for this app's member, with the gate. Cache it until validUntil."""
        return for_app(store, app_)

    @rt.post("/api/v1/usage")
    def v1_usage(data: dict[str, Any] = Body(...), app_: dict = Depends(current_app)):
        """Report usage: one {item, seconds, at, idem_key, session?} or {usage: [...]}. Always accepted."""
        return report(store, app_, data["usage"] if isinstance(data.get("usage"), list) else [data])

    return rt
