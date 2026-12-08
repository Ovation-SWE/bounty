"""Repeat rules for recurring tasks and habits.

A rule is one short string:
    daily            every day
    every:N          every N days
    weekly:MO,WE,FR  on these weekdays
    monthly:15       on this day of the month (the last day in shorter months)

The next occurrence keeps the time of day of the previous due time, in the offset it was given in.
"""

import calendar
from datetime import datetime, timedelta

DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


class RuleError(ValueError):
    pass


def parse(rule: str) -> tuple[str, object]:
    rule = rule.strip().lower()
    if rule == "daily":
        return "every", 1
    kind, _, arg = rule.partition(":")
    if kind == "every":
        try:
            n = int(arg)
        except ValueError:
            raise RuleError("every:N needs a whole number of days, e.g. every:2") from None
        if not 1 <= n <= 365:
            raise RuleError("every:N needs N between 1 and 365")
        return "every", n
    if kind == "weekly":
        days = [d.strip().upper() for d in arg.split(",") if d.strip()]
        if not days or any(d not in DAYS for d in days):
            raise RuleError("weekly needs weekdays, e.g. weekly:MO,WE,FR")
        return "weekly", sorted({DAYS.index(d) for d in days})
    if kind == "monthly":
        try:
            d = int(arg)
        except ValueError:
            raise RuleError("monthly needs a day of the month, e.g. monthly:15") from None
        if not 1 <= d <= 31:
            raise RuleError("monthly needs a day between 1 and 31")
        return "monthly", d
    raise RuleError(f"Unknown repeat rule {rule!r}. Use daily, every:N, weekly:MO,WE or monthly:15.")


def normalize(rule: str | None) -> str | None:
    if not rule:
        return None
    kind, arg = parse(rule)
    if kind == "every":
        return "daily" if arg == 1 else f"every:{arg}"
    if kind == "weekly":
        return "weekly:" + ",".join(DAYS[d] for d in arg)
    return f"monthly:{arg}"


def next_due(rule: str, prev: datetime) -> datetime:
    kind, arg = parse(rule)
    if kind == "every":
        return prev + timedelta(days=arg)
    if kind == "weekly":
        for step in range(1, 8):
            t = prev + timedelta(days=step)
            if t.weekday() in arg:
                return t
    # monthly
    y, m = (prev.year, prev.month + 1) if prev.month < 12 else (prev.year + 1, 1)
    return prev.replace(year=y, month=m, day=min(arg, calendar.monthrange(y, m)[1]))


def after(rule: str, prev: datetime, now: datetime) -> datetime:
    """The first occurrence after `prev` that is still in the future, skipping missed ones."""
    t = next_due(rule, prev)
    for _ in range(1000):
        if t > now:
            return t
        t = next_due(rule, t)
    return t
