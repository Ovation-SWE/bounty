"""The minute loop: penalties for overdue tasks, due-soon reminders, the next round of repeating tasks,
and the daily backup.

`tick()` is idempotent: running it twice in the same minute changes nothing the second time.
"""

import asyncio
import logging
from datetime import datetime, timedelta

from . import backup, changes, ledger, notify, tasks
from .db import Store, iso, now as utcnow, parse_time, points

log = logging.getLogger("bounty.scheduler")


def tick(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    charged = reminded = 0
    # Due times are stored normalised (db.iso), so they compare as strings and the partial index on
    # open tasks' due does the work: only what is overdue or nearly due is read each minute.
    for r in store.all("SELECT * FROM tasks WHERE status = 'open' AND due < ? AND penalized = 0", iso(now)):
        if parse_time(r["due"]) >= now:
            continue
        with store.tx():
            if r["penalty"] > 0:
                ledger.record(store, "penalty", r["penalty"], raw=True, task_id=r["id"], item=r["title"],
                              note="overdue", idem_key=f"penalty:{r['id']}")
            store.run("UPDATE tasks SET penalized = 1 WHERE id = ?", r["id"])
            changes.expire_for_task(store, r["id"])
            tasks.spawn_next(store, r)
        charged += 1
        if r["penalty"] > 0:
            notify.send(store, "owner", f"Overdue: {r['title']}", f"-{points(r['penalty']):g} points", "/")

    window = timedelta(minutes=store.setting("reminderMinutes", 60))
    for r in store.all("SELECT * FROM tasks WHERE status = 'open' AND due >= ? AND due <= ? AND reminded = 0",
                       iso(now), iso(now + window)):
        due = parse_time(r["due"])
        if now <= due <= now + window:
            store.run("UPDATE tasks SET reminded = 1 WHERE id = ?", r["id"])
            mins = max(1, round((due - now).total_seconds() / 60))
            notify.send(store, "owner", f"Due soon: {r['title']}",
                        f"Due in {mins} min. Worth {points(r['points']):g} points"
                        + (f", -{points(r['penalty']):g} if missed." if r["penalty"] else "."), "/")
            reminded += 1
    made = None
    try:
        made = backup.daily(store, now)
    except Exception:  # noqa: BLE001 - a failed backup must not stop penalties and reminders
        log.exception("daily backup failed")
    return {"penalized": charged, "reminded": reminded, "backup": made and made["name"]}


async def run(store: Store, every: float = 60) -> None:
    while True:
        try:
            await asyncio.to_thread(tick, store)
        except Exception:  # noqa: BLE001 - keep the loop alive
            log.exception("scheduler tick failed")
        await asyncio.sleep(every)
