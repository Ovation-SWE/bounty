"""Task edits and deletes by the task's member, each with its activity record.

Every edit and delete of a task goes through here (the API, bulk actions, re-plans, moves, the weekly plan), not
`tasks.update` / `tasks.delete` directly, so the activity log sees all of them. Nothing waits on anyone: with
accountability partners instead of reviewers, an edit applies at once. (The `changes` table keeps the change requests
from before; nothing writes to it any more.)

Deleting an open task that is already past its due time is a failure (failures.py), as if the scheduler had got
there first: deleting it is no way round the member's partner hearing about it.
"""

from . import activity, failures, tasks
from .db import Store, now, parse_time


def edit(store: Store, user: dict, task_id: int, data: dict) -> dict:
    """Apply an edit. Returns the task as saved. A due time moved later may tell the partner (failures.py)."""
    r = tasks.visible(store, user, task_id)
    t = activity.edited(store, user, r, tasks.update(store, task_id, data))
    if r["due"] and t.get("due") and parse_time(t["due"]) > parse_time(r["due"]):
        failures.signal_postponed(store, task_id)
    return t


def delete(store: Store, user: dict, task_id: int) -> None:
    r = tasks.visible(store, user, task_id)
    failed = None
    with store.tx():
        if r["status"] == "open" and r["due"] and parse_time(r["due"]) < now():
            failed = failures.record(store, r)
        tasks.delete(store, task_id)
        activity.record(store, r["user_id"], user["id"], "deleted", task_id, title=r["title"])
    failures.notify_partner(store, failed)
