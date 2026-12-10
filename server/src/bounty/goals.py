"""Daily and weekly goals, days off, and goal streaks, per member. Read from the tasks; only settings are stored.

A goal is a number of tasks completed: `daily` per day, `weekly` per week (Monday to Sunday), in the member's
own timezone. 0 turns a goal off. A completion counts while it is done or approved (a rejection takes it back).
There is no points goal: a member sets their own tasks' points, so a points target would reward inflating them.

Days off are weekdays (`daysOff`, e.g. ["sat", "sun"]) and vacations (date ranges in the `vacations` table, the
last day included; an open-ended one lasts until it is ended). A day off pauses goal streaks: it neither breaks
nor extends them, even if the goal was met. A week made only of days off pauses the weekly streak the same way.
Today (and this week) can't break a streak while it is still going: it only adds once the goal is met.
Days off never touch the ledger or penalties: a task due on a day off is charged as on any other day.
Repeating tasks' streaks (streaks.py) use `days_off()` too: a miss on a day off is left out instead of breaking.

Streaks are worked out over the whole history with today's settings (goal and days off), as Todoist does.

Settings live in user_settings: goalDaily, goalWeekly, daysOff, goalNotify (and goalNotifiedOn, the last day
the "goal reached" notification went out; it goes out once a day, from the scheduler, when goalNotify is on).
"""

from datetime import UTC, date, datetime, time, timedelta

from . import notify, tasks
from .db import Store, iso, now as utcnow, parse_time

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_DAILY, DEFAULT_WEEKLY = 5, 25
MAX_DAILY, MAX_WEEKLY = 1000, 7000
DONE = "status IN ('done', 'approved')"


class GoalError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- the member's calendar ----------------------------------------------------------------------------

def zone(store: Store, user_id: int):
    return tasks.zone(store, user_id) or UTC


def local_today(store: Store, user_id: int, when: datetime | None = None) -> date:
    return (when or utcnow()).astimezone(zone(store, user_id)).date()


def day_start(d: date, tz) -> datetime:
    """The start of local day `d`, as an aware datetime (store it with iso())."""
    return datetime.combine(d, time(0), tzinfo=tz)


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _offset(t: datetime, tz) -> int:
    return int(t.astimezone(tz).utcoffset().total_seconds() // 60)


def _segments(tz, start: datetime, end: datetime) -> list[tuple[datetime | None, int]]:
    """The zone's UTC offsets (minutes) between start and end: [(from, offset)], oldest first."""
    segs: list[tuple[datetime | None, int]] = [(None, _offset(start, tz))]
    t = start
    while t < end:
        n = min(t + timedelta(days=7), end)
        if _offset(n, tz) != _offset(t, tz):
            lo, hi = t, n
            while hi - lo > timedelta(seconds=1):
                mid = lo + (hi - lo) / 2
                lo, hi = (mid, hi) if _offset(mid, tz) == _offset(lo, tz) else (lo, mid)
            segs.append((hi.replace(microsecond=0), _offset(hi, tz)))
        t = n
    return segs


def day_sql(col: str, tz, start: datetime, end: datetime) -> tuple[str, list]:
    """An SQL expression for the local date (YYYY-MM-DD) of a stored UTC time `col` between start and end,
    exact across daylight-saving changes, and its arguments (they come before any others in the query)."""
    segs = _segments(tz, start, end)
    mod = lambda m: f"{m:+d} minutes"  # noqa: E731
    if len(segs) == 1:
        return f"date({col}, ?)", [mod(segs[0][1])]
    whens, args = [], []
    for at, m in reversed(segs[1:]):
        whens.append(f"WHEN {col} >= ? THEN ?")
        args += [iso(at), mod(m)]
    return f"date({col}, CASE {' '.join(whens)} ELSE ? END)", [*args, mod(segs[0][1])]


def completions_by_day(store: Store, user_id: int, tz, start: datetime, end: datetime,
                       where: str = "", args: tuple = ()) -> dict[str, int]:
    """Completed tasks per local day ("YYYY-MM-DD" -> n) between start and end (UTC datetimes)."""
    expr, eargs = day_sql("done_at", tz, start, end)
    return {r["d"]: r["n"] for r in store.all(
        f"SELECT {expr} AS d, COUNT(*) AS n FROM tasks WHERE user_id = ? AND done_at IS NOT NULL"
        f" AND done_at >= ? AND done_at < ? AND {DONE}{where} GROUP BY d",
        *eargs, user_id, iso(start), iso(end), *args)}


# --- settings ------------------------------------------------------------------------------------------

def _vacation(r) -> dict:
    return {"id": r["id"], "start": r["start_day"], "end": r["end_day"], "note": r["note"]}


def vacations(store: Store, user_id: int) -> list[dict]:
    return [_vacation(r) for r in store.all("SELECT * FROM vacations WHERE user_id = ? ORDER BY start_day, id", user_id)]


def settings(store: Store, user_id: int, when: datetime | None = None) -> dict:
    vs = vacations(store, user_id)
    today = local_today(store, user_id, when).isoformat()
    return {
        "daily": store.user_setting(user_id, "goalDaily", DEFAULT_DAILY),
        "weekly": store.user_setting(user_id, "goalWeekly", DEFAULT_WEEKLY),
        "daysOff": store.user_setting(user_id, "daysOff", []),
        "notify": store.user_setting(user_id, "goalNotify", False),
        "vacations": vs,
        "onVacation": any(v["start"] <= today and (v["end"] is None or v["end"] >= today) for v in vs),
    }


def _count(v, name: str, top: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= top:
        raise GoalError(f"{name} must be a whole number from 0 to {top} (0 turns it off).")
    return v


def update(store: Store, user: dict, data: dict) -> dict:
    """Change your own goals: daily, weekly, daysOff (weekday names), notify. Unknown keys are refused."""
    unknown = set(data) - {"daily", "weekly", "daysOff", "notify"}
    if unknown:
        raise GoalError(f"Unknown goal setting {sorted(unknown)[0]!r}.")
    uid = user["id"]
    clean = {}
    if "daily" in data:
        clean["goalDaily"] = _count(data["daily"], "daily", MAX_DAILY)
    if "weekly" in data:
        clean["goalWeekly"] = _count(data["weekly"], "weekly", MAX_WEEKLY)
    if "daysOff" in data:
        days = data["daysOff"] or []
        if not isinstance(days, list) or any(not isinstance(d, str) or d.lower()[:3] not in WEEKDAYS for d in days):
            raise GoalError("daysOff is a list of weekdays: mon, tue, wed, thu, fri, sat, sun.")
        days = sorted({d.lower()[:3] for d in days}, key=WEEKDAYS.index)
        if len(days) == 7:
            raise GoalError("Keep at least one day a week that isn't a day off.")
        clean["daysOff"] = days
    if "notify" in data:
        if not isinstance(data["notify"], bool):
            raise GoalError("notify is true or false.")
        clean["goalNotify"] = data["notify"]
    with store.tx():
        for k, v in clean.items():
            store.set_user_setting(uid, k, v)
    return settings(store, uid)


def _day(s, name: str) -> str:
    try:
        return date.fromisoformat(str(s)).isoformat()
    except ValueError:
        raise GoalError(f"{name} must be a date (YYYY-MM-DD).") from None


def add_vacation(store: Store, user: dict, start: str | None = None, end: str | None = None, note: str = "",
                 when: datetime | None = None) -> dict:
    """A vacation from `start` (default today) to `end` (inclusive; None: until you end it)."""
    start = _day(start, "start") if start else local_today(store, user["id"], when).isoformat()
    end = _day(end, "end") if end else None
    if end and end < start:
        raise GoalError("A vacation can't end before it starts.")
    cur = store.run("INSERT INTO vacations (user_id, start_day, end_day, note, created) VALUES (?, ?, ?, ?, ?)",
                    user["id"], start, end, str(note or "")[:200], iso())
    return _vacation(store.one("SELECT * FROM vacations WHERE id = ?", cur.lastrowid))


def end_vacation(store: Store, user: dict, when: datetime | None = None) -> dict:
    """End the vacations going on now: yesterday becomes their last day, so today counts again. One that only
    started today is removed. Vacations still to come are kept."""
    today = local_today(store, user["id"], when)
    ended = 0
    with store.tx():
        for r in store.all("SELECT * FROM vacations WHERE user_id = ? AND start_day <= ? AND (end_day IS NULL OR end_day >= ?)",
                           user["id"], today.isoformat(), today.isoformat()):
            if r["start_day"] >= today.isoformat():
                store.run("DELETE FROM vacations WHERE id = ?", r["id"])
            else:
                store.run("UPDATE vacations SET end_day = ? WHERE id = ?", (today - timedelta(days=1)).isoformat(), r["id"])
            ended += 1
    return {"ended": ended, **settings(store, user["id"], when)}


def delete_vacation(store: Store, user: dict, vacation_id: int) -> dict:
    if not store.run("DELETE FROM vacations WHERE id = ? AND user_id = ?", vacation_id, user["id"]).rowcount:
        raise GoalError(f"No vacation #{vacation_id}.", 404)
    return settings(store, user["id"])


class DaysOff:
    """Is a local date a day off (a weekday off, or in a vacation)? `at()` takes a stored UTC time."""

    def __init__(self, weekdays, ranges, tz):
        self.weekdays = {WEEKDAYS.index(d) for d in weekdays if d in WEEKDAYS}
        self.ranges = [(date.fromisoformat(s), date.fromisoformat(e) if e else date.max) for s, e in ranges]
        self.tz = tz

    def __call__(self, d: date) -> bool:
        return d.weekday() in self.weekdays or any(s <= d <= e for s, e in self.ranges)

    def at(self, stored: str) -> bool:
        return self(parse_time(stored).astimezone(self.tz).date())

    def __bool__(self) -> bool:
        return bool(self.weekdays or self.ranges)


def days_off(store: Store, user_id: int) -> DaysOff:
    return DaysOff(store.user_setting(user_id, "daysOff", []),
                   [(r["start_day"], r["end_day"]) for r in store.all(
                       "SELECT start_day, end_day FROM vacations WHERE user_id = ?", user_id)],
                   zone(store, user_id))


# --- progress and streaks ------------------------------------------------------------------------------

def today(store: Store, user_id: int, when: datetime | None = None) -> dict:
    """Today's and this week's goal and count, cheaply (for the summary)."""
    tz = zone(store, user_id)
    d = local_today(store, user_id, when)
    r = store.one(f"SELECT COUNT(*) FILTER (WHERE done_at >= ?) AS d, COUNT(*) AS w FROM tasks WHERE user_id = ?"
                  f" AND done_at IS NOT NULL AND done_at >= ? AND {DONE}",
                  iso(day_start(d, tz)), user_id, iso(day_start(monday(d), tz)))
    return {"daily": store.user_setting(user_id, "goalDaily", DEFAULT_DAILY), "doneToday": r["d"],
            "weekly": store.user_setting(user_id, "goalWeekly", DEFAULT_WEEKLY), "doneWeek": r["w"],
            "dayOff": days_off(store, user_id)(d)}


def _streak(periods: list[tuple[int, bool]], goal: int) -> dict:
    """periods: (count, off) oldest first, the last one still going. Returns current and longest runs."""
    if not goal:
        return {"current": 0, "longest": 0}
    run = longest = 0
    last = len(periods) - 1
    for i, (n, off) in enumerate(periods):
        if off:
            continue
        if n >= goal:
            run += 1
            longest = max(longest, run)
        elif i != last:
            run = 0
    return {"current": run, "longest": longest}


def progress(store: Store, user_id: int, when: datetime | None = None) -> dict:
    """Goals, today's and this week's progress, the last 7 days, and the daily and weekly goal streaks."""
    s = settings(store, user_id, when)
    tz = zone(store, user_id)
    d = local_today(store, user_id, when)
    off = days_off(store, user_id)
    first = store.one(f"SELECT MIN(done_at) AS f FROM tasks WHERE user_id = ? AND done_at IS NOT NULL AND {DONE}",
                      user_id)["f"]
    first_day = min(parse_time(first).astimezone(tz).date(), d) if first else d
    first_day = monday(first_day)
    counts = completions_by_day(store, user_id, tz, day_start(first_day, tz), day_start(d + timedelta(days=1), tz))
    days = [first_day + timedelta(days=i) for i in range((d - first_day).days + 1)]
    daily = [(counts.get(x.isoformat(), 0), off(x)) for x in days]
    weekly = []
    for i in range(0, len(days), 7):
        week = days[i:i + 7]
        weekly.append((sum(counts.get(x.isoformat(), 0) for x in week),
                       len(week) == 7 and all(off(x) for x in week)))
    done_today, done_week = daily[-1][0], weekly[-1][0]
    return {
        "today": d.isoformat(), "weekStart": monday(d).isoformat(),
        "daily": {"goal": s["daily"], "done": done_today, "met": bool(s["daily"]) and done_today >= s["daily"],
                  "dayOff": off(d), **_streak(daily, s["daily"])},
        "weekly": {"goal": s["weekly"], "done": done_week, "met": bool(s["weekly"]) and done_week >= s["weekly"],
                   **_streak(weekly, s["weekly"])},
        "last7": [{"date": x.isoformat(), "done": n, "off": o, "met": bool(s["daily"]) and n >= s["daily"]}
                  for x, (n, o) in zip(days[-7:], daily[-7:], strict=True)],
        "settings": s,
    }


# --- the "goal reached" notification (from the scheduler's minute loop) -------------------------------

def notify_reached(store: Store, when: datetime | None = None) -> int:
    sent = 0
    for r in store.all("SELECT user_id FROM user_settings WHERE key = 'goalNotify' AND value = 'true'"):
        uid = r["user_id"]
        t = today(store, uid, when)
        day = local_today(store, uid, when).isoformat()
        if not t["daily"] or t["doneToday"] < t["daily"] or store.user_setting(uid, "goalNotifiedOn") == day:
            continue
        store.set_user_setting(uid, "goalNotifiedOn", day)
        streak = progress(store, uid, when)["daily"]["current"]
        notify.send(store, uid, "Daily goal reached",
                    f"{t['doneToday']} tasks done today." + (f" Goal streak: {streak} days." if streak > 1 else ""),
                    "/#insights")
        sent += 1
    return sent


# --- export and import ---------------------------------------------------------------------------------

def export(store: Store, user_id: int) -> dict:
    s = settings(store, user_id)
    return {k: s[k] for k in ("daily", "weekly", "daysOff", "notify", "vacations")}


def import_doc(store: Store, user: dict, doc) -> str:
    """Goals from a Bounty export: taken only when you haven't set any of your own; vacations are added
    unless the same one is there. Returns "imported", "kept" (yours were kept) or "none"."""
    if not isinstance(doc, dict):
        return "none"
    uid = user["id"]
    mine = store.one("SELECT 1 FROM user_settings WHERE user_id = ? AND key IN ('goalDaily', 'goalWeekly', 'daysOff',"
                     " 'goalNotify')", uid)
    result = "kept" if mine else "imported"
    if not mine:
        try:
            update(store, user, {k: doc[k] for k in ("daily", "weekly", "daysOff", "notify") if k in doc})
        except GoalError:
            result = "none"
    have = {(v["start"], v["end"]) for v in vacations(store, uid)}
    for v in doc.get("vacations") or []:
        if isinstance(v, dict) and v.get("start") and (v.get("start"), v.get("end")) not in have:
            try:
                add_vacation(store, user, v.get("start"), v.get("end"), v.get("note") or "")
                if result == "none":
                    result = "imported"
            except GoalError:
                pass
    return result
