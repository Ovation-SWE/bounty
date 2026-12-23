"""The activity log: what happened to a member's tasks, and who did it. Append-only.

Each row belongs to the task's member (`user_id`); `actor_id` is who acted: the member, someone who offered the task (or,
in older rows, their reviewer), or nobody (None) for the server itself. Rows are never edited or deleted (the table's
triggers refuse it), so a deleted task keeps its history; `data.title` keeps its name.

Kinds:
    created      a task was added (by anyone, through any path: quick add, an offer, an import, a template)
    updated      fields changed (`data.fields`)
    change_requested  an edit or delete went to the reviewer (`data.summary`; older rows only)
    completed    checked off (`data.points`)
    reopened     a check-off was undone
    approved, rejected   by the reviewer (`data.note`; older rows only)
    deleted      deleted, or archived because it has points history (`data.archived`)
    commented    a comment was added (`data.commentId`)
    attached     a file was attached (`data.attachmentId`, `data.name`)
    replanned    given a fresh start (recovery.replan: `data.due`)
    started      a work session began (`data.minutes` planned)
    stopped      a work session ended (`data.minutes` worked, `data.outcome`: done, stopped or expired)
    snoozed      a reminder of the task was snoozed (`data.minutes`)
    postponed    its due time moved later (`data.from`, `data.to`)
    postpone_undone  a postponement taken straight back: the due time moved back to where it was within UNDO_MINUTES
                 (`data.postponed`: that row's id). Queries that count postponements leave those out (NOT_UNDONE).
    stuck        the member said they're stuck on it (`data.note`)

Hooks are one line each, at the lifecycle choke points: tasks.insert / complete / undo and
edits.edit / delete, plus comments.add and attachments.add, recovery.replan, work.start / _end,
reminders.snooze, tasks.update (postponed, postpone_undone) and avoidance.stuck.
"""

import json
from datetime import timedelta

from . import members
from .db import Store, iso, now, parse_time

UNDO_MINUTES = 15  # how long moving a due time back still takes a postponement back (an Undo, a slip of the finger)

# For a query over `activity a`: leave out postponements that were taken straight back.
NOT_UNDONE = ("NOT EXISTS (SELECT 1 FROM activity u WHERE u.kind = 'postpone_undone' AND u.task_id = a.task_id"
              " AND json_extract(u.data, '$.postponed') = a.id)")

EDIT_FIELDS = ("title", "notes", "points", "penalty", "project", "tags", "due", "repeat", "effort", "dread", "cue",
               "firstStep")
MAX_LIMIT = 200


class ActivityError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def record(store: Store, user_id: int, actor_id: int | None, kind: str, task_id: int | None = None, **data) -> int:
    """Append one entry. With a task and no `title` in `data`, the task's title is kept with it."""
    data = {k: v for k, v in data.items() if v is not None}
    if task_id is not None and "title" not in data:
        r = store.one("SELECT title FROM tasks WHERE id = ?", task_id)
        if r:
            data["title"] = r["title"]
    if kind == "deleted" and task_id is not None:  # a task with points history is archived, not deleted
        data.setdefault("archived", store.one("SELECT 1 FROM tasks WHERE id = ?", task_id) is not None)
    cur = store.run("INSERT INTO activity (user_id, actor_id, task_id, kind, data, at) VALUES (?, ?, ?, ?, ?, ?)",
                    user_id, actor_id, task_id, kind, json.dumps(data, ensure_ascii=False), iso())
    return cur.lastrowid


def unpostpone(store: Store, user_id: int, task_id: int, before: str, after: str) -> int | None:
    """A due time moved earlier, from `before` to `after`: if that undoes the task's last postponement (made in the
    last UNDO_MINUTES, from `after` to `before`), record so, and it no longer counts. Returns the new row's id."""
    r = store.one("SELECT a.id, a.data FROM activity a WHERE a.task_id = ? AND a.kind = 'postponed' AND a.at >= ?"
                  f" AND {NOT_UNDONE} ORDER BY a.id DESC LIMIT 1", task_id, iso(now() - timedelta(minutes=UNDO_MINUTES)))
    if not r:
        return None
    d = json.loads(r["data"])
    if parse_time(d["to"]) != parse_time(before) or parse_time(d["from"]) != parse_time(after):
        return None
    return record(store, user_id, None, "postpone_undone", task_id, postponed=r["id"])


def edited(store: Store, actor: dict, before, after: dict) -> dict:
    """Record which fields an edit changed (`before`: the task's row, `after`: tasks.to_dict). Returns `after`."""
    from .tasks import to_dict
    old = to_dict(before)
    fields = [k for k in EDIT_FIELDS if k in after and old.get(k) != after.get(k)]
    if fields:
        record(store, before["user_id"], actor["id"], "updated", before["id"], title=after.get("title"), fields=fields)
    return after


def to_dict(r) -> dict:
    return {"id": r["id"], "userId": r["user_id"], "actorId": r["actor_id"], "actor": r["actor"],
            "taskId": r["task_id"], "kind": r["kind"], "data": json.loads(r["data"]), "at": r["at"]}


def _query(store: Store, where: str, args: list, limit: int, before: int | None) -> list[dict]:
    if before is not None:
        where += " AND a.id < ?"
        args.append(before)
    args.append(max(1, min(int(limit), MAX_LIMIT)))
    return [to_dict(r) for r in store.all(
        "SELECT a.*, u.name AS actor FROM activity a LEFT JOIN users u ON u.id = a.actor_id"
        f" WHERE {where} ORDER BY a.id DESC LIMIT ?", *args)]


def feed(store: Store, user_id: int, task_id: int | None = None, limit: int = 50,
         before: int | None = None) -> list[dict]:
    """A member's activity, newest first. Page with `before` (the last id you got)."""
    where, args = "a.user_id = ?", [user_id]
    if task_id is not None:
        where += " AND a.task_id = ?"
        args.append(task_id)
    return _query(store, where, args, limit, before)


def for_task(store: Store, viewer: dict, task_id: int, limit: int = 50, before: int | None = None) -> list[dict]:
    """One task's history, for its member. Works for a deleted task too (its member's rows)."""
    r = store.one("SELECT user_id FROM tasks WHERE id = ?", task_id) or \
        store.one("SELECT user_id FROM activity WHERE task_id = ? LIMIT 1", task_id)
    if not r or not members.can_view(store, viewer, r["user_id"]):
        raise ActivityError(f"No task #{task_id}.", 404)
    return feed(store, r["user_id"], task_id, limit, before)


def export(store: Store, user_id: int) -> list[dict]:
    return [to_dict(r) for r in store.all(
        "SELECT a.*, u.name AS actor FROM activity a LEFT JOIN users u ON u.id = a.actor_id"
        " WHERE a.user_id = ? ORDER BY a.id", user_id)]
