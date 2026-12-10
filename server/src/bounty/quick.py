"""One-line task parsing: "gym mon wed fri 6pm 40p #health" -> a task's fields.

Plain rules, no guessing. A word is taken only when it matches one of these exactly (any case):

    40p  40pt  40pts      points
    !8                    penalty if missed
    #label  @project      labels (any number) and a project (one); a new name makes a new one
    /section              a section of that project (one)
    p1  p2  p3  p4        priority (p1 highest; p4, the default, is none)
    6pm  6:30pm  18:00  noon          time of day (default 23:59, like the CLI)
    today  tomorrow  mon..sun  monday..sunday   a day; a weekday means the next one
    2026-12-24  12/24     a date (M/D rolls to next year once it has passed)
    +30m  +2h  +3d        from now
    daily  weekly  monthly  every day  every 2 days  every mon  every:2  weekly:MO,WE  monthly:15
    mon wed fri           two or more weekdays repeat weekly on those days

Whatever is left is the title. Everything is read in the member's timezone and returned as UTC.
`parse_line` never raises on odd input: unknown words stay in the title.
"""

import calendar
import re
from datetime import UTC, datetime, time, timedelta, tzinfo

from . import recur
from .db import iso

WEEKDAYS = {}
for i, names in enumerate([("mon", "monday"), ("tue", "tues", "tuesday"), ("wed", "weds", "wednesday"),
                           ("thu", "thur", "thurs", "thursday"), ("fri", "friday"), ("sat", "saturday"),
                           ("sun", "sunday")]):
    for n in names:
        WEEKDAYS[n] = i

PTS = re.compile(r"^(\d+(?:\.\d+)?)(?:p|pt|pts)$")
PEN = re.compile(r"^!(\d+(?:\.\d+)?)$")
TAG = re.compile(r"^#([\w-]+)$")
PROJ = re.compile(r"^@([\w-]+)$")
SECTION = re.compile(r"^/([\w-]+)$")
PRIORITY = re.compile(r"^p([1-4])$")
T12 = re.compile(r"^(\d{1,2})(?::(\d{2}))?(am|pm)$")
T24 = re.compile(r"^(\d{1,2}):(\d{2})$")
ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
M_D = re.compile(r"^(\d{1,2})/(\d{1,2})$")
REL = re.compile(r"^\+(\d+)([mhd])$")
RULE = re.compile(r"^(?:every|weekly|monthly):\S+$")
EVERY_N = re.compile(r"^(\d{1,3})$")


def _clock(tok: str) -> time | None:
    if tok == "noon":
        return time(12)
    if m := T12.match(tok):
        h, mi = int(m[1]), int(m[2] or 0)
        if 1 <= h <= 12 and mi < 60:
            return time(h % 12 + (12 if m[3] == "pm" else 0), mi)
    elif m := T24.match(tok):
        h, mi = int(m[1]), int(m[2])
        if h < 24 and mi < 60:
            return time(h, mi)
    return None


def _day_matches(rule: str | None, d) -> bool:
    if not rule:
        return True
    kind, arg = recur.parse(rule)
    if kind == "weekly":
        return d.weekday() in arg
    if kind == "monthly":
        return d.day == min(arg, calendar.monthrange(d.year, d.month)[1])
    return True


def parse_line(text: str, now: datetime, tz: tzinfo | None = None) -> dict:
    tz = tz or UTC
    local_now = now.astimezone(tz)
    toks = text.split()
    low = [t.lower().rstrip(",") for t in toks]
    used = [False] * len(toks)
    out = {"points": None, "penalty": None, "tags": [], "project": None, "section": None, "priority": None}
    clock = date = rel = None
    weekdays: list[int] = []
    rule: str | None = None
    weekly_word = monthly_word = False
    recognized: list[str] = []

    def take(*idx: int):
        for i in idx:
            used[i] = True
        recognized.append(" ".join(toks[i] for i in idx))

    i = 0
    while i < len(toks):
        t = low[i]
        if m := PTS.match(t):
            if out["points"] is None and float(m[1]) > 0:
                out["points"] = float(m[1])
                take(i)
        elif m := PEN.match(t):
            if out["penalty"] is None:
                out["penalty"] = float(m[1])
                take(i)
        elif m := TAG.match(t):
            out["tags"].append(m[1])
            take(i)
        elif m := PROJ.match(t):
            if out["project"] is None:
                out["project"] = m[1]
                take(i)
        elif m := SECTION.match(t):
            if out["section"] is None:
                out["section"] = m[1]
                take(i)
        elif m := PRIORITY.match(t):
            if out["priority"] is None:
                out["priority"] = int(m[1])
                take(i)
        elif (c := _clock(t)) and clock is None:
            clock = c
            take(i)
        elif m := ISO_DATE.match(t):
            try:
                date = datetime(int(m[1]), int(m[2]), int(m[3])).date()
                take(i)
            except ValueError:
                pass
        elif m := M_D.match(t):
            try:
                d = datetime(local_now.year, int(m[1]), int(m[2])).date()
                date = d if d >= local_now.date() else d.replace(year=d.year + 1)
                take(i)
            except ValueError:
                pass
        elif m := REL.match(t):
            rel = timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[m[2]]: int(m[1])})
            take(i)
        elif t == "today" or t == "tomorrow":
            date = local_now.date() + timedelta(days=t == "tomorrow")
            take(i)
        elif t == "daily":
            rule = "daily"
            take(i)
        elif t == "weekly":
            weekly_word = True
            take(i)
        elif t == "monthly":
            monthly_word = True
            take(i)
        elif t == "every" and i + 1 < len(toks):
            nxt = low[i + 1]
            if nxt in ("day", "days"):
                rule = "daily"
                take(i, i + 1)
                i += 1
            elif nxt in WEEKDAYS:
                weekdays.append(WEEKDAYS[nxt])
                weekly_word = True
                take(i, i + 1)
                i += 1
            elif EVERY_N.match(nxt) and i + 2 < len(toks) and low[i + 2] in ("day", "days") and 1 <= int(nxt) <= 365:
                rule = recur.normalize(f"every:{nxt}")
                take(i, i + 1, i + 2)
                i += 2
        elif RULE.match(t):
            try:
                rule = recur.normalize(t)
                take(i)
            except recur.RuleError:
                pass
        elif t in WEEKDAYS:
            weekdays.append(WEEKDAYS[t])
            take(i)
        i += 1

    # --- the repeat rule ---
    days = sorted(set(weekdays))
    if not rule:
        if weekly_word or len(days) >= 2:
            if days:
                rule = recur.normalize("weekly:" + ",".join(recur.DAYS[d] for d in days))
            # a bare "weekly" waits for the due date below
        elif monthly_word:
            pass

    # --- the due time ---
    due = None
    if rel is not None:
        due = local_now + rel
    elif date or clock or days or rule or weekly_word or monthly_word:
        at = clock or time(23, 59)
        start = date or local_now.date()
        pred_rule = rule
        if not date and not rule and days:
            pred_rule = recur.normalize("weekly:" + ",".join(recur.DAYS[d] for d in days))
        for step in range(0, 800):
            d = start + timedelta(days=step)
            cand = datetime.combine(d, at, tzinfo=tz)
            if date and step == 0:
                due = cand  # an explicit date is taken as given, even if it has passed
                break
            if _day_matches(pred_rule, d) and cand > local_now:
                due = cand
                break
        if due is not None and not rule:
            if weekly_word:
                rule = f"weekly:{recur.DAYS[due.weekday()]}"
            elif monthly_word:
                rule = f"monthly:{due.day}"
    out["due"] = iso(due.astimezone(UTC)) if due else None
    out["repeat"] = rule if (rule and out["due"]) else None
    out["title"] = " ".join(t for t, u in zip(toks, used) if not u)
    out["recognized"] = recognized
    return out


def task_fields(parsed: dict) -> dict:
    """The parsed fields that `tasks.create` takes, leaving out what the line didn't say."""
    d = {k: parsed[k] for k in ("title", "points", "penalty", "due", "repeat", "project", "section", "priority")
         if parsed.get(k) not in (None, "")}
    if parsed.get("tags"):
        d["tags"] = parsed["tags"]
    return d
