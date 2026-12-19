"""The minute loop: penalties for overdue tasks, reminders, the next round of repeating tasks, and the daily backup.

Overdue (recovery.py): with a rescue window (`rescueHours` > 0) a task with a penalty first gets one soft notice when it
falls due, with a re-plan button, and its penalty is charged (and a repeat's next round made) only at due + N hours,
if it is still open and not re-planned. With `softFail` the notices say what happened to the task, never to the
person, and end with one action. Without either setting, the notice is the plain "Overdue: <title> / -5 points".

Marking a task overdue for good records a failure (failures.py), which the member's accountability partner hears
about unless the task is labelled private.

Each member is handled on their own: a penalty comes out of the task's member's wallet, reminders use that
member's reminder setting, and repeats follow their timezone. A task's own reminders fire from reminders.py;
a task without time reminders of its own gets the member's default "due soon" reminder here, as it always did.

`tick()` is idempotent: running it twice in the same minute changes nothing the second time.
"""

import asyncio
import logging
from datetime import datetime, timedelta

from . import backup, comeback, failures, goals, ledger, notify, recovery, reminders, tasks
from .db import Store, iso, now as utcnow, parse_time, points

log = logging.getLogger("bounty.scheduler")

DEFAULT_REMINDER_MINUTES = 60


def tick(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    charged = reminded = 0
    # Due times are stored normalised (db.iso), so they compare as strings and the partial index on
    # open tasks' due does the work: only what is overdue or nearly due is read each minute.
    prefs: dict[int, dict] = {}

    def pref(uid: int) -> dict:
        if uid not in prefs:
            prefs[uid] = recovery.settings(store, uid)
        return prefs[uid]

    # A closed account (accounts.py) is left alone: nothing is charged, and reopening it doesn't charge either.
    for r in store.all("SELECT * FROM tasks WHERE status = 'open' AND due < ? AND penalized = 0 AND user_id NOT IN"
                       " (SELECT id FROM users WHERE disabled IS NOT NULL)", iso(now)):
        due = parse_time(r["due"])
        if due >= now:
            continue
        p = pref(r["user_id"])
        if r["penalty"] > 0 and now < due + timedelta(hours=p["rescueHours"]):
            if not r["overdue_noticed"]:  # in the rescue window: one soft notice, no penalty yet
                store.run("UPDATE tasks SET overdue_noticed = 1 WHERE id = ?", r["id"])
                n = p["rescueHours"]
                notify.send(store, r["user_id"], f"Overdue: {r['title']}",
                            f"It happens. Re-plan it within {n} hour{'s' if n != 1 else ''} and there's no penalty.",
                            reminders.task_url(r["id"]), extra=replan_extra(r["id"]))
            continue
        with store.tx():
            if r["penalty"] > 0:
                ledger.record(store, r["user_id"], "penalty", r["penalty"], raw=True, task_id=r["id"],
                              item=r["title"], note="overdue", idem_key=f"penalty:{r['id']}")
            store.run("UPDATE tasks SET penalized = 1 WHERE id = ?", r["id"])
            failed = failures.record(store, r)
            tasks.spawn_next(store, r)
        charged += 1
        failures.notify_partner(store, failed)  # the member's partner hears, unless the task is private
        if r["penalty"] > 0:
            if p["softFail"]:
                cost = f"-{points(r['penalty']):g} points. " if p["showPenaltyInNotice"] else ""
                notify.send(store, r["user_id"], f"Overdue: {r['title']}",
                            f"{cost}It happens. Pick a new time, or make it smaller.",
                            reminders.task_url(r["id"]), extra=replan_extra(r["id"]))
            else:
                notify.send(store, r["user_id"], f"Overdue: {r['title']}", f"-{points(r['penalty']):g} points", "/")

    for u in store.all("SELECT id FROM users WHERE disabled IS NULL"):
        window = timedelta(minutes=store.user_setting(u["id"], "reminderMinutes", DEFAULT_REMINDER_MINUTES))
        for r in store.all("SELECT * FROM tasks WHERE user_id = ? AND status = 'open' AND due >= ? AND due <= ?"
                           " AND reminded = 0 AND NOT EXISTS (SELECT 1 FROM reminders x WHERE x.task_id = tasks.id"
                           " AND x.kind != 'location')", u["id"], iso(now), iso(now + window)):
            due = parse_time(r["due"])
            if now <= due <= now + window:
                store.run("UPDATE tasks SET reminded = 1 WHERE id = ?", r["id"])
                mins = max(1, round((due - now).total_seconds() / 60))
                notify.send(store, r["user_id"], f"Due soon: {r['title']}",
                            f"Due in {mins} min. Worth {points(r['points']):g} points"
                            + (f", -{points(r['penalty']):g} if missed." if r["penalty"] else ".") + reminders.cue_line(r),
                            reminders.task_url(r["id"]), extra=reminders.push_extra(r["id"], None))
                reminded += 1
    reminded += reminders.fire_due(store, now)
    try:
        goals.notify_reached(store, now)  # "daily goal reached", for members who turned it on
    except Exception:  # noqa: BLE001 - a goal notification must not stop the backup
        log.exception("goal notifications failed")
    try:
        from . import work
        work.expire(store, now)  # sessions left running long past their plan
        comeback.nudge(store, now)  # one gentle note after a few days away
        comeback.week_prompt(store, now)  # the weekly (and monthly) fresh start
        from . import allowance
        allowance.heads_up(store, now)  # the allowance tightens within a week
    except Exception:  # noqa: BLE001 - must not stop the backup
        log.exception("recovery notifications failed")
    made = None
    try:
        made = backup.daily(store, now)
    except Exception:  # noqa: BLE001 - a failed backup must not stop penalties and reminders
        log.exception("daily backup failed")
    return {"penalized": charged, "reminded": reminded, "backup": made and made["name"]}


def replan_extra(task_id: int) -> dict:
    """An overdue notice's button: re-plan (the service worker opens the task's re-plan sheet)."""
    return {"task": task_id, "reminder": None, "actions": ["replan"]}


async def run(store: Store, every: float = 60) -> None:
    while True:
        try:
            await asyncio.to_thread(tick, store)
        except Exception:  # noqa: BLE001 - keep the loop alive
            log.exception("scheduler tick failed")
        await asyncio.sleep(every)
