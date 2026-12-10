"""Bulk actions: one action on many tasks, each through its normal path, with a result per task.

    complete                 tasks.complete (only the member checks off their own tasks)
    reschedule   date|due    changes.edit; `date` (YYYY-MM-DD) keeps each task's clock time (6pm if it had none),
                             `due` sets one exact time, null clears it
    move         projectId, sectionId, parentId, index      changes.edit, like POST /api/tasks/{id}/move
    priority     priority    changes.edit
    label / unlabel  label   changes.edit of the task's labels
    edit         fields      changes.edit with any task fields
    delete                   changes.delete

Edits that ease a penalty wait for the reviewer as usual: that task's result carries the `change` request.
A failed task doesn't stop the others. With an `idem_key`, a retry returns the first answer and does nothing again.
"""

import json
from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import changes, tasks
from .db import Store, iso, now, parse_time
from .tasks import TaskError

ACTIONS = ("complete", "reschedule", "move", "priority", "label", "unlabel", "edit", "delete")
MAX_IDS = 500


class BulkError(ValueError):
    status = 400


def _on_day(store: Store, user_id: int, current: str | None, day: str) -> str:
    """`day` at the clock time of `current` in the member's timezone (6pm if there was none)."""
    tz = tasks.zone(store, user_id)
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        raise BulkError(f"date is YYYY-MM-DD, not {day!r}.") from None
    clock = parse_time(current).astimezone(tz).time() if current else time(18)
    return iso(datetime.combine(d, clock, tz))


def _one(store: Store, user: dict, action: str, task_id: int, data: dict) -> dict:
    if action == "complete":
        t = tasks.complete(store, user, task_id)
        return {"task": t}
    if action == "delete":
        change = changes.delete(store, user, task_id)
        return {"deleted": change is None, "change": change}
    r = tasks.visible(store, user, task_id)
    if action == "reschedule":
        # `field`: due (the deadline, by default) or scheduledAt (the calendar moves what placed the task there)
        col, cur = ("scheduledAt", r["scheduled_at"]) if data.get("field") == "scheduledAt" else ("due", r["due"])
        if data.get("date"):
            fields = {col: _on_day(store, r["user_id"], cur, str(data["date"]))}
        elif "due" in data:
            fields = {col: data["due"]}
        else:
            raise BulkError("Say when: date (YYYY-MM-DD) or due (an ISO time, or null for none).")
    elif action == "move":
        fields = {k: data[k] for k in tasks.PLACEMENT if k in data}
    elif action == "priority":
        fields = {"priority": data.get("priority")}
    elif action in ("label", "unlabel"):
        name = str(data.get("label") or "").strip().lstrip("#@")
        if not name:
            raise BulkError("Name the label.")
        have = json.loads(r["tags"])
        if action == "label":
            fields = {"labels": sorted({*have, name})}
        else:
            fields = {"labels": [x for x in have if x.lower() != name.lower()]}
    else:  # edit
        fields = data.get("fields") or {}
        if not isinstance(fields, dict) or not fields:
            raise BulkError("edit needs fields to change.")
    out: dict = {}
    if fields:
        with store.tx():
            task, change = changes.edit(store, user, task_id, fields)
            if action == "move" and data.get("index") is not None:
                tasks.reorder(store, task_id, data["index"])
                task = tasks.get(store, task_id)
        out = {"task": task, "change": change}
    elif action == "move" and data.get("index") is not None:
        tasks.reorder(store, task_id, data["index"])
        out = {"task": tasks.get(store, task_id), "change": None}
    return out


def apply(store: Store, user: dict, data: dict) -> dict:
    action = data.get("action")
    if action not in ACTIONS:
        raise BulkError(f"action is one of: {', '.join(ACTIONS)}.")
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise BulkError("ids is a list of task ids.")
    if len(ids) > MAX_IDS:
        raise BulkError(f"At most {MAX_IDS} tasks at once.")
    key = data.get("idem_key")
    if key is not None:
        key = str(key)[:200]
        old = store.one("SELECT result FROM bulk_ops WHERE user_id = ? AND idem_key = ?", user["id"], key)
        if old:
            return {**json.loads(old["result"]), "replayed": True}
    results = []
    for task_id in dict.fromkeys(ids):  # each once, in the order given
        try:
            results.append({"id": task_id, "ok": True, **_one(store, user, action, task_id, data)})
        except (TaskError, BulkError, ValueError) as e:
            results.append({"id": task_id, "ok": False, "error": str(e), "status": getattr(e, "status", 400)})
    ok = sum(r["ok"] for r in results)
    out = {"action": action, "ok": ok, "failed": len(results) - ok,
           "changes": sum(1 for r in results if r.get("change")), "results": results}
    if key is not None:
        store.run("INSERT OR IGNORE INTO bulk_ops (user_id, idem_key, result, created) VALUES (?, ?, ?, ?)",
                  user["id"], key, json.dumps(out), iso())
        store.run("DELETE FROM bulk_ops WHERE user_id = ? AND created < ?", user["id"],
                  iso(now() - timedelta(days=7)))
    return out


def router(store: Store, current_user: Callable) -> APIRouter:
    r = APIRouter()

    @r.post("/api/tasks/bulk")
    def bulk(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """{action, ids, ...}: see bulk.py. Returns {action, ok, failed, changes, results: [{id, ok, ...}]}."""
        return apply(store, user, data)

    return r
