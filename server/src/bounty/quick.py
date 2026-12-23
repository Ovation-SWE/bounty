"""One-line task parsing: "gym mon wed fri 6pm 40p #health" -> a task's fields.

Plain rules, no guessing. A word is taken only when it matches one of these exactly (any case):

    40p  40pt  40pts      points; also "40 points", "40 pts", "for 40 points", "worth 40 points"
    !8                    penalty if missed; also "penalty 8", "penalty of 8", "8 penalty"
    #label  @project      labels (any number) and a project (one); a new name makes a new one
                          also "label home", "tag home", "project work", "in project work" (one word)
    /section              a section of that project (one); also "section errands"
    p1  p2  p3  p4        priority (p1 highest; p4, the default, is none); also "priority 2", "priority high",
                          "high priority" (urgent 1, high 2, medium 3, low 4)
    6pm  6:30pm  18:00  noon  midnight   time of day (default 23:59, like the CLI); also "6 pm", "at 6pm"
    today  tomorrow  tmrw  mon..sun  monday..sunday   a day; a weekday means the next one ("on fri", "by fri",
                          "next fri" too); "tonight" is today at 8pm; "morning" 9am, "afternoon" 3pm,
                          "evening" 6pm, "night" 8pm right after a day ("tomorrow morning")
    next week  this weekend   the coming Monday, the coming Saturday
    2026-12-24  12/24     a date (M/D rolls to next year once it has passed)
    +30m  +2h  +3d        from now; also "in 30 minutes", "in 2 hours", "in 3 days", "in a week"
    daily  weekly  monthly  every day  everyday  every weekday  every 2 days  every mon  every:2  weekly:MO,WE
    mon wed fri           two or more weekdays repeat weekly on those days
    ~45m  ~1h  ~1.5h      effort: how long the work takes (minutes or hours)
    d1 .. d5              dread: how much you dread it (1 fine, 5 dreading it)
    > open the doc        everything after a lone ">" is the smallest first step
    +Sam  +anyone         who it's for: an offer to that member, or a board post anyone allowed may claim (the
                          name is resolved by the caller: `to`; +30m stays a time, a name starts with a letter)
    plan:sat  plan:2027-01-05@2pm   planned for (when you mean to do it; costs nothing, unlike the due time):
                          a day (today, tomorrow, a weekday: the next one, 2027-01-05, 1/5), optionally @ a time
                          (default 9am); also plan:tomorrow@18:30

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

PTS = re.compile(r"^(\d+(?:\.\d+)?)(?:p|pt|pts|point|points)$")
NUM = re.compile(r"^\d+(?:\.\d+)?$")
NAME = re.compile(r"^[\w-]+$")
POINT_WORDS = {"p", "pt", "pts", "point", "points"}
PRIORITY_WORDS = {"urgent": 1, "high": 2, "medium": 3, "normal": 4, "low": 4, "none": 4}
PART_OF_DAY = {"morning": time(9), "afternoon": time(15), "evening": time(18), "night": time(20)}
UNITS = {"min": "minutes", "mins": "minutes", "minute": "minutes", "minutes": "minutes", "hr": "hours", "hrs": "hours",
         "hour": "hours", "hours": "hours", "day": "days", "days": "days", "week": "weeks", "weeks": "weeks"}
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
TO = re.compile(r"^\+([A-Za-z][\w.-]*)$")
RULE = re.compile(r"^(?:every|weekly|monthly):\S+$")
EVERY_N = re.compile(r"^(\d{1,3})$")
EFFORT = re.compile(r"^~(\d+(?:\.\d+)?)(m|min|h)$")
DREAD = re.compile(r"^d([1-5])$")
PLAN = re.compile(r"^plan:([^@\s]+)(?:@(\S+))?$")
PLAN_DEFAULT = time(9)


def _plan(day: str, at: str | None, local_now: datetime, tz: tzinfo) -> datetime | None:
    """A "plan:" token's time, or None when it doesn't read."""
    clock = PLAN_DEFAULT
    if at is not None:
        clock = _clock(at)
        if clock is None:
            return None
    today = local_now.date()
    if day == "today":
        d = today
    elif day in ("tomorrow", "tmrw", "tmr"):
        d = today + timedelta(days=1)
    elif day in WEEKDAYS:
        d = today + timedelta(days=(WEEKDAYS[day] - today.weekday()) % 7)
        if datetime.combine(d, clock, tzinfo=tz) <= local_now:
            d += timedelta(days=7)
    elif m := ISO_DATE.match(day):
        try:
            d = datetime(int(m[1]), int(m[2]), int(m[3])).date()
        except ValueError:
            return None
    elif m := M_D.match(day):
        try:
            d = datetime(today.year, int(m[1]), int(m[2])).date()
        except ValueError:
            return None
        if d < today:
            d = d.replace(year=d.year + 1)
    else:
        return None
    return datetime.combine(d, clock, tzinfo=tz)


def _clock(tok: str) -> time | None:
    if tok == "noon":
        return time(12)
    if tok == "midnight":
        return time(0)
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
    first_step = None
    if ">" in toks:  # "write report fri > open the doc": everything after a lone ">" is the first step, as is
        cut = toks.index(">")
        first_step = " ".join(toks[cut + 1:]) or None
        toks = toks[:cut]
    low = [t.lower().rstrip(",") for t in toks]
    used = [False] * len(toks)
    out = {"points": None, "penalty": None, "tags": [], "project": None, "section": None, "priority": None,
           "effort": None, "dread": None, "firstStep": first_step, "scheduledAt": None, "to": None}
    clock = date = rel = None
    weekdays: list[int] = []
    rule: str | None = None
    weekly_word = monthly_word = False
    recognized: list[str] = []

    def take(*idx: int):
        for i in idx:
            used[i] = True
        recognized.append(" ".join(toks[i] for i in idx))

    def word(j: int) -> str:
        return low[j].rstrip(".;:!?") if 0 <= j < len(toks) and not used[j] else ""

    def is_day(w: str) -> bool:
        return w in WEEKDAYS or w in ("today", "tomorrow", "tmrw", "tmr") or bool(ISO_DATE.match(w) or M_D.match(w))

    day_at = -2  # where the last day word was, so "tomorrow morning" can read "morning"
    i = 0
    while i < len(toks):
        t = low[i]
        nx, nx2 = word(i + 1), word(i + 2)
        before = word(i - 1)
        # --- natural phrases (two or three words) ---
        if NUM.match(t) and nx in POINT_WORDS and out["points"] is None and float(t) > 0:
            out["points"] = float(t)  # "10 points", "for 10 points", "worth 10 pts"
            take(*([i - 1] if before in ("for", "worth") else []), i, i + 1)
            i += 2
            continue
        if t == "penalty" and out["penalty"] is None and (NUM.match(nx) or (nx == "of" and NUM.match(nx2))):
            n = 2 if NUM.match(nx) else 3
            out["penalty"] = float(low[i + n - 1])
            take(*range(i, i + n))
            i += n
            continue
        if NUM.match(t) and nx == "penalty" and out["penalty"] is None:
            out["penalty"] = float(t)
            take(i, i + 1)
            i += 2
            continue
        if t in ("project", "proj") and out["project"] is None and NAME.match(toks[i + 1].rstrip(",.;") if nx else ""):
            out["project"] = toks[i + 1].rstrip(",.;")  # "project work", "in project work"
            take(*([i - 1] if before in ("in", "to", "into", "for", "under") else []), i, i + 1)
            i += 2
            continue
        if t == "section" and out["section"] is None and nx and NAME.match(toks[i + 1].rstrip(",.;")):
            out["section"] = toks[i + 1].rstrip(",.;")
            take(*([i - 1] if before in ("in", "to", "into", "under") else []), i, i + 1)
            i += 2
            continue
        if t in ("label", "tag") and nx and NAME.match(toks[i + 1].rstrip(",.;")):
            out["tags"].append(toks[i + 1].rstrip(",.;"))
            take(i, i + 1)
            i += 2
            continue
        if t == "priority" and out["priority"] is None and (nx in PRIORITY_WORDS or nx in ("1", "2", "3", "4")):
            out["priority"] = PRIORITY_WORDS.get(nx) or int(nx)
            take(i, i + 1)
            i += 2
            continue
        if t in PRIORITY_WORDS and nx == "priority" and out["priority"] is None:
            out["priority"] = PRIORITY_WORDS[t]
            take(i, i + 1)
            i += 2
            continue
        if NUM.match(t) and "." not in t and nx in ("am", "pm") and clock is None and (c := _clock(t + nx)):
            clock = c  # "6 pm"
            take(*([i - 1] if before == "at" else []), i, i + 1)
            i += 2
            continue
        if t in ("at", "on", "by") and (_clock(nx) or is_day(nx) or (NUM.match(nx) and nx2 in ("am", "pm"))):
            used[i] = True  # "at 6pm", "on fri", "by tomorrow": the next word is read as usual
            i += 1
            continue
        if t == "in" and (NUM.match(nx) or nx in ("a", "an")) and nx2 in UNITS and rel is None:
            n = 1 if nx in ("a", "an") else float(nx)
            unit = UNITS[nx2]
            rel = timedelta(days=7 * n) if unit == "weeks" else timedelta(**{unit: n})
            take(i, i + 1, i + 2)
            i += 3
            continue
        if t == "next" and nx == "week" and date is None:
            date = local_now.date() + timedelta(days=(7 - local_now.weekday()) or 7)  # the coming Monday
            take(i, i + 1)
            i += 2
            continue
        if t == "next" and nx in WEEKDAYS:
            used[i] = True  # "next fri": the coming Friday, read below
            i += 1
            continue
        if t == "this" and nx == "weekend" and date is None:
            date = local_now.date() + timedelta(days=(5 - local_now.weekday()) % 7)  # the coming Saturday
            take(i, i + 1)
            i += 2
            continue
        if t == "every" and nx == "weekday" and rule is None:
            rule = recur.normalize("weekly:MO,TU,WE,TH,FR")
            take(i, i + 1)
            i += 2
            continue
        if t == "everyday" and rule is None:
            rule = "daily"
            take(i)
            i += 1
            continue
        if t == "tonight" and date is None:
            date = local_now.date()
            clock = clock or time(20)
            take(i)
            i += 1
            continue
        if t in ("tmrw", "tmr") and date is None:
            date = local_now.date() + timedelta(days=1)
            take(i)
            day_at = i
            i += 1
            continue
        if t in PART_OF_DAY and day_at == i - 1 and clock is None:
            clock = PART_OF_DAY[t]
            take(i)
            i += 1
            continue
        if (m := PLAN.match(t.rstrip(",.;"))) and out["scheduledAt"] is None:
            if (when := _plan(m[1], m[2], local_now, tz)) is not None:
                out["scheduledAt"] = iso(when.astimezone(UTC))
                take(i)
            i += 1
            continue
        if t in WEEKDAYS or t in ("today", "tomorrow"):
            day_at = i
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
        elif (m := EFFORT.match(t)) and out["effort"] is None:
            mins = float(m[1]) * (60 if m[2] == "h" else 1)
            if 0 < mins <= 10080:
                out["effort"] = round(mins)
                take(i)
        elif (m := DREAD.match(t)) and out["dread"] is None:
            out["dread"] = int(m[1])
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
        elif (m := TO.match(toks[i].rstrip(",;"))) and out["to"] is None:
            out["to"] = m[1].rstrip(".")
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
    if due is not None and due < local_now:  # "today 9am" said at 3pm: say so, and offer the next time it comes round
        nxt = None
        if rel is None:
            nxt = next(c for k in range(3) if (c := datetime.combine(local_now.date() + timedelta(days=k),
                                                                     due.time(), tzinfo=tz)) > local_now)
        out["duePast"] = True
        out["dueSuggest"] = iso(nxt.astimezone(UTC)) if nxt else None
    out["repeat"] = rule if (rule and out["due"]) else None
    out["title"] = " ".join(t for t, u in zip(toks, used) if not u)
    out["recognized"] = recognized
    return out


def task_fields(parsed: dict) -> dict:
    """The parsed fields that `tasks.create` takes, leaving out what the line didn't say."""
    d = {k: parsed[k] for k in ("title", "points", "penalty", "due", "repeat", "project", "section", "priority",
                                "effort", "dread", "firstStep", "scheduledAt") if parsed.get(k) not in (None, "")}
    if parsed.get("tags"):
        d["tags"] = parsed["tags"]
    return d
