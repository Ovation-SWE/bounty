"""The pressure model: how tight the member's deadlines are, as one number, and the daily allowance it gives.

A pure function, no I/O, so it can be simulated (scripts/pressure_sim.py) and property-tested (tests/test_pressure.py).
allowance.py feeds it the member's open tasks, settings and calendar.

Work items. One per leaf task (no open sub-tasks), plus one per parent with its own explicit effort:
    remaining = max(0, (effort ?? durationMin ?? defaultEffortMin) - workedMin)   (a parent: explicit effort only)
    due       = its own, else the nearest ancestor's; none: undated
    weight    = by the best priority of it and its ancestors: P1 1.5, P2 1.2, P3 1.0, P4 0.8
Dread and points never enter the model (dread earns help, not weight; points are a reward, not urgency).

Capacity. `focusMinPerDay` on each day that isn't a day off, a vacation or a pause, spread over `workWindow`; C(d)
is the capacity from now until deadline d, at least FLOOR_CAPACITY minutes.

Load (earliest-deadline cumulative demand). For each distinct deadline d within `horizonDays`, D(d) is the weighted
remaining effort of every item due by d, and load_d = D(d) / C(d). Overdue items count with C = FLOOR_CAPACITY. The
deadline with the largest load_d is the binding one; its items, largest first, are the reasons shown.

    load      = clamp(max_d load_d + undatedRamp, 0, 1)            (0 on a paused day)
    undatedRamp = min(0.15, 0.015 * sum over undated items of min(1, age_days / 60))
    allowance = floor + (default - floor) * (1 - load) ** curve

The ramp differs from the spec's mean-of-ages: a mean can rise when a young undated task is finished, and finishing
something must never lower the allowance. A sum of capped ages only grows with more, older undated tasks.
"""

import heapq
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo

WEIGHTS = {1: 1.5, 2: 1.2, 3: 1.0, 4: 0.8}
FLOOR_CAPACITY = 30.0
RAMP_MAX, RAMP_EACH, RAMP_AGE_DAYS = 0.15, 0.015, 60
FORECAST_DAYS = (1, 3, 7, 14)
REASONS = 10

DEFAULTS = {"allowanceDefaultMin": 120, "allowanceFloorMin": 20, "focusMinPerDay": 240, "workWindow": "08:00-22:00",
            "defaultEffortMin": 30, "horizonDays": 60, "curve": 1.0}


@dataclass
class Calendar:
    """The member's days: their timezone, which local dates give no capacity, and whether a date is paused."""
    tz: tzinfo
    off: Callable[[date], bool] = lambda d: False
    paused: Callable[[date], bool] = lambda d: False


@dataclass
class Item:
    task_id: int
    title: str
    minutes: float  # weighted remaining
    raw: float  # remaining, unweighted
    due: datetime | None
    created: datetime
    extra: dict = field(default_factory=dict)


def _window(s: str) -> tuple[int, int]:
    a, b = s.split("-")
    return int(a[:2]) * 60 + int(a[3:]), int(b[:2]) * 60 + int(b[3:])


def items_of(tasks: list[dict], settings: dict) -> list[Item]:
    """Work items from open tasks: dicts with id, title, parentId, effort, durationMin, workedMin, due (datetime or
    None), priority, created (datetime), hasChildren (any sub-task, done ones too). Tasks whose parent isn't in the
    list are top level. A task that has ever had sub-tasks is a parent: finishing its last sub-task must not turn it
    into a fresh default-sized leaf (finishing something never lowers the allowance)."""
    by_id = {t["id"]: t for t in tasks}
    has_kids = {t["parentId"] for t in tasks if t.get("parentId") in by_id} | {t["id"] for t in tasks if t.get("hasChildren")}
    default = settings["defaultEffortMin"]
    out = []
    for t in tasks:
        chain, p, seen = [t], t.get("parentId"), {t["id"]}
        while p in by_id and p not in seen:
            seen.add(p)
            chain.append(by_id[p])
            p = by_id[p].get("parentId")
        if t["id"] in has_kids:
            if not t.get("effort"):
                continue
            base = t["effort"]
        else:
            base = t.get("effort") or t.get("durationMin") or default
        remaining = max(0.0, float(base) - float(t.get("workedMin") or 0))
        if remaining <= 0:
            continue
        due = next((c["due"] for c in chain if c.get("due")), None)
        prio = min((c.get("priority") or 4) for c in chain)
        out.append(Item(t["id"], t.get("title", ""), remaining * WEIGHTS.get(prio, 0.8), remaining, due,
                        t["created"]))
    return out


def capacity(start: datetime, end: datetime, settings: dict, cal: Calendar) -> float:
    """Focus minutes between start and end: each day's `focusMinPerDay` spread over its work window."""
    if end <= start:
        return 0.0
    ws, we = _window(settings["workWindow"])
    per_min = settings["focusMinPerDay"] / (we - ws)
    a, b = start.astimezone(cal.tz), end.astimezone(cal.tz)
    total, d = 0.0, a.date()
    while d <= b.date():
        if not (cal.off(d) or cal.paused(d)):
            lo = datetime.combine(d, time(0), tzinfo=cal.tz) + timedelta(minutes=ws)
            hi = datetime.combine(d, time(0), tzinfo=cal.tz) + timedelta(minutes=we)
            s, e = max(lo, a), min(hi, b)
            if e > s:
                total += (e - s).total_seconds() / 60 * per_min
        d += timedelta(days=1)
    return total


def _load(items: list[Item], settings: dict, now: datetime, cal: Calendar) -> dict:
    horizon = now + timedelta(days=settings["horizonDays"])
    dated = sorted((i for i in items if i.due is not None and i.due <= horizon), key=lambda i: i.due)
    best = {"load": 0.0, "deadline": None, "demand": 0.0, "capacity": 0.0, "overdue": False, "upto": 0}
    demand, k = 0.0, 0
    overdue = [i for i in dated if i.due <= now]
    if overdue:
        demand = sum(i.minutes for i in overdue)
        k = len(overdue)
        best = {"load": demand / FLOOR_CAPACITY, "deadline": max(i.due for i in overdue), "demand": demand,
                "capacity": FLOOR_CAPACITY, "overdue": True, "upto": k}
    rest = dated[k:]
    cap, cap_at = 0.0, now
    j = 0
    while j < len(rest):
        d = rest[j].due
        while j < len(rest) and rest[j].due == d:
            demand += rest[j].minutes
            j += 1
        cap += capacity(cap_at, d, settings, cal)
        cap_at = d
        c = max(FLOOR_CAPACITY, cap)
        if demand / c > best["load"]:
            best = {"load": demand / c, "deadline": d, "demand": demand, "capacity": c, "overdue": False, "upto": k + j}
    undated = [i for i in items if i.due is None]
    ramp = min(RAMP_MAX, RAMP_EACH * sum(min(1.0, max(0.0, (now - i.created).total_seconds() / 86400) / RAMP_AGE_DAYS)
                                         for i in undated))
    best["reasons"] = heapq.nsmallest(REASONS, dated[:best["upto"]], key=lambda i: (-i.raw, i.task_id))
    best["ramp"] = ramp
    return best


def compute(items: list[Item], settings: dict, now: datetime, cal: Calendar, forecast: bool = True) -> dict:
    s = {**DEFAULTS, **settings}
    floor, default = float(s["allowanceFloorMin"]), float(s["allowanceDefaultMin"])
    paused = cal.paused(now.astimezone(cal.tz).date())
    b = _load(items, s, now, cal)
    load = 0.0 if paused else min(1.0, max(0.0, b["load"] + b["ramp"]))
    allowance = floor + (default - floor) * (1 - load) ** float(s["curve"])
    out = {
        "load": round(load, 4), "allowanceMin": int(round(allowance)), "floorMin": int(floor), "defaultMin": int(default),
        "paused": paused, "undatedRamp": round(b["ramp"], 4),
        "binding": None if b["deadline"] is None or paused else {
            "deadline": b["deadline"].isoformat(timespec="seconds"), "overdue": b["overdue"],
            "demandMin": int(round(b["demand"])), "capacityMin": int(round(b["capacity"])),
            "items": [{"taskId": i.task_id, "title": i.title, "minutes": int(round(i.raw))} for i in b["reasons"]],
        },
    }
    if forecast:
        out["forecast"] = []
        for n in FORECAST_DAYS:
            f = compute(items, s, now + timedelta(days=n), cal, forecast=False)
            top = f["binding"]["items"][0] if f["binding"] and f["binding"]["items"] else None
            out["forecast"].append({"inDays": n, "allowanceMin": f["allowanceMin"], "load": f["load"],
                                    "because": top})
    return out
