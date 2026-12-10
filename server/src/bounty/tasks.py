"""Tasks: create, edit, check off, review.

Every task belongs to one member (`user_id`) and pays into that member's wallet.

Lifecycle:
    open --(its member checks it off: points paid now)--> done --(their reviewer approves)--> approved
                                                            \\--(reviewer rejects: points taken back)--> rejected
Without a reviewer, checking a task off goes straight to approved.
The member can undo a check-off while it awaits review (or any time, without a reviewer).
An open task past its due time is overdue; the scheduler charges its penalty once.
A task is visible to its member and their reviewer, and to nobody else (`visible`).
"""

import json

from . import activity, ledger, members, notify, recur
from .db import Store, cents, iso, now, parse_time, points

EDITABLE = ("title", "notes", "points", "penalty", "project", "tags", "due", "repeat")


class TaskError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def to_dict(r) -> dict:
    due = r["due"]
    return {
        "id": r["id"], "title": r["title"], "notes": r["notes"], "points": points(r["points"]),
        "penalty": points(r["penalty"]), "project": r["project"], "tags": json.loads(r["tags"]),
        "due": due, "repeat": r["rrule"], "status": r["status"], "created": r["created"],
        "doneAt": r["done_at"], "reviewedAt": r["reviewed_at"], "reviewNote": r["review_note"],
        "overdue": bool(due and r["status"] == "open" and parse_time(due) < now()),
        "penalized": bool(r["penalized"]), "series": r["series"], "offeredBy": r["offered_by"],
        "userId": r["user_id"],
    }


def get(store: Store, task_id: int) -> dict:
    return to_dict(_row(store, task_id))


def _row(store: Store, task_id: int):
    r = store.one("SELECT * FROM tasks WHERE id = ?", task_id)
    if not r:
        raise TaskError(f"No task #{task_id}.", 404)
    return r


def visible(store: Store, viewer: dict, task_id: int):
    """The task's row, if `viewer` is its member or their reviewer. Anyone else gets the same 404 as for a task
    that doesn't exist."""
    r = store.one("SELECT * FROM tasks WHERE id = ?", task_id)
    if not r or not members.can_view(store, viewer, r["user_id"]):
        raise TaskError(f"No task #{task_id}.", 404)
    return r


def zone(store: Store, user_id: int | None):
    """A member's timezone (None: UTC)."""
    return recur.zone(store.user_setting(user_id, "timezone"))


def list_tasks(store: Store, user_id: int, status: str | None = None, project: str | None = None,
               tag: str | None = None, q: str | None = None, limit: int = 500, offset: int = 0) -> list[dict]:
    sql, args = "SELECT * FROM tasks WHERE user_id = ?", [user_id]
    if status == "active":
        sql += " AND status IN ('open', 'done')"
    elif status:
        sql += " AND status = ?"
        args.append(status)
    else:
        sql += " AND status != 'archived'"
    if project is not None:
        sql += " AND project = ?"
        args.append(project)
    if tag:
        sql += " AND EXISTS (SELECT 1 FROM json_each(tasks.tags) WHERE value = ?)"
        args.append(tag)
    if q:
        sql += " AND (title LIKE ? OR notes LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'done' THEN 1 ELSE 2 END," \
           " due IS NULL, due, id DESC LIMIT ? OFFSET ?"
    args += [max(1, min(limit, 1000)), max(0, offset)]
    return [to_dict(r) for r in store.all(sql, *args)]


def facets(store: Store, user_id: int) -> dict:
    projects = [r["project"] for r in store.all(
        "SELECT DISTINCT project FROM tasks WHERE user_id = ? AND project != '' AND status != 'archived'"
        " ORDER BY project", user_id)]
    tags = [r["value"] for r in store.all(
        "SELECT DISTINCT j.value FROM tasks, json_each(tasks.tags) j WHERE tasks.user_id = ?"
        " AND tasks.status != 'archived' ORDER BY j.value", user_id)]
    return {"projects": projects, "tags": tags}


def _clean(data: dict, partial: bool) -> dict:
    out: dict = {}
    for k in EDITABLE:
        if k not in data:
            continue
        v = data[k]
        if k == "title":
            v = str(v or "").strip()
            if not v:
                raise TaskError("A task needs a title.")
            out[k] = v[:300]
        elif k == "notes":
            out[k] = str(v or "")[:5000]
        elif k in ("points", "penalty"):
            if v is None and k == "penalty":
                out[k] = None
                continue
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0 or v > 100000:
                raise TaskError(f"{k.title()} must be a number from 0 to 100000.")
            if k == "points" and v <= 0:
                raise TaskError("A task must be worth more than 0 points.")
            out[k] = cents(v)
        elif k == "project":
            out[k] = str(v or "").strip()[:100]
        elif k == "tags":
            if isinstance(v, str):
                v = [t for t in v.replace(",", " ").split()]
            out[k] = json.dumps(sorted({str(t).strip().lstrip("#")[:50] for t in (v or []) if str(t).strip()}))
        elif k == "due":
            if v in (None, ""):
                out[k] = None
            else:
                try:
                    out[k] = iso(parse_time(str(v)))
                except ValueError:
                    raise TaskError(f"Bad due time {v!r}; use ISO 8601, e.g. 2026-12-24T18:00:00+01:00.") from None
        elif k == "repeat":
            try:
                out["rrule"] = recur.normalize(v)
            except recur.RuleError as e:
                raise TaskError(str(e)) from None
    if not partial:
        if "title" not in out:
            raise TaskError("A task needs a title.")
        if "points" not in out:
            raise TaskError("A task needs a point value.")
    return out


def create(store: Store, user: dict, data: dict, member: int | None = None) -> dict:
    """Add a task to the user's own list, or, as their reviewer, to `member`'s."""
    owner = members.target(store, user, member)
    d = _clean(data, partial=False)
    if d.get("rrule") and not d.get("due"):
        raise TaskError("A repeating task needs a due time to repeat from.")
    penalty = d.get("penalty")
    if penalty is None:
        penalty = d["points"] // 2
    task_id = insert(store, owner, d, penalty, user["id"])
    if owner != user["id"]:
        notify.send(store, owner, f"New bounty: {d['title']}", f"{points(d['points']):g} points, from {user['name']}",
                    "/")
    return get(store, task_id)


def insert(store: Store, user_id: int, d: dict, penalty: int, created_by: int | None,
           offered_by: str | None = None) -> int:
    """Insert an open task on `user_id`'s list from cleaned fields (see `_clean`); `penalty` is in hundredths."""
    cur = store.run(
        "INSERT INTO tasks (user_id, title, notes, points, penalty, project, tags, due, rrule, created, created_by,"
        " offered_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        user_id, d["title"], d.get("notes", ""), d["points"], penalty, d.get("project", ""), d.get("tags", "[]"),
        d.get("due"), d.get("rrule"), iso(), created_by, offered_by)
    activity.record(store, user_id, created_by, "created", cur.lastrowid, title=d["title"], offeredBy=offered_by)
    return cur.lastrowid


def update(store: Store, task_id: int, data: dict) -> dict:
    r = _row(store, task_id)
    if r["status"] != "open":
        raise TaskError("Only open tasks can be edited.", 409)
    d = _clean(data, partial=True)
    if "penalty" in d and d["penalty"] is None:
        d["penalty"] = d.get("points", r["points"]) // 2
    rrule = d.get("rrule", r["rrule"])
    due = d.get("due", r["due"])
    if rrule and not due:
        raise TaskError("A repeating task needs a due time to repeat from.")
    cols = {"rrule" if k == "repeat" else k: v for k, v in d.items()}
    if "due" in cols and cols["due"] != r["due"]:
        cols["reminded"] = 0
        if not r["penalized"] or cols["due"] is None:
            cols["penalized"] = 0
    if cols:
        store.run(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", *cols.values(), task_id)
    if {"due", "scheduled_at"} & cols.keys():
        from . import reminders
        reminders.retime_task(store, task_id)  # relative reminders follow the task's time
    return get(store, task_id)


def delete(store: Store, task_id: int) -> None:
    r = _row(store, task_id)
    if r["status"] == "done":
        raise TaskError("This task is waiting for review; undo it first.", 409)
    used = store.one("SELECT 1 FROM entries WHERE task_id = ?", task_id)
    if used:
        store.run("UPDATE tasks SET status = 'archived' WHERE id = ?", task_id)
    else:
        store.run("DELETE FROM tasks WHERE id = ?", task_id)


def complete(store: Store, user: dict, task_id: int) -> dict:
    with store.tx():
        r = visible(store, user, task_id)
        if r["user_id"] != user["id"]:
            raise TaskError("Only the member whose task it is checks it off; you review it.", 403)
        reviewer = members.reviewer_of(store, r["user_id"])
        if r["status"] != "open":
            raise TaskError("This task isn't open.", 409)
        status = "done" if reviewer else "approved"
        store.run("UPDATE tasks SET status = ?, done_at = ?, reviewed_at = ? WHERE id = ?",
                  status, iso(), None if reviewer else iso(), task_id)
        ledger.record(store, r["user_id"], "earn", r["points"], raw=True, task_id=task_id, item=r["title"])
        activity.record(store, r["user_id"], user["id"], "completed", task_id, points=points(r["points"]))
        spawn_next(store, r)
    if reviewer:
        notify.send(store, reviewer, f"Review: {r['title']}",
                    f"{user['name']} checked it off for {points(r['points']):g} points. Approve or reject it.",
                    f"/#review-{task_id}")
    return get(store, task_id)


def undo(store: Store, user: dict, task_id: int) -> dict:
    with store.tx():
        r = visible(store, user, task_id)
        if r["user_id"] != user["id"]:
            raise TaskError("Only the member whose task it is can undo a check-off.", 403)
        reviewed = members.has_reviewer(store, r["user_id"])
        if not (r["status"] == "done" or (r["status"] == "approved" and not reviewed)):
            raise TaskError("Only a task that is checked off and not yet reviewed can be undone.", 409)
        store.run("UPDATE tasks SET status = 'open', done_at = NULL, reviewed_at = NULL WHERE id = ?", task_id)
        ledger.record(store, r["user_id"], "revoke", r["points"], raw=True, task_id=task_id, item=r["title"],
                      note="undone")
        activity.record(store, r["user_id"], user["id"], "reopened", task_id)
    return get(store, task_id)


def review(store: Store, user: dict, task_id: int, approve: bool, note: str = "") -> dict:
    with store.tx():
        r = visible(store, user, task_id)
        if not members.reviews(store, user["id"], r["user_id"]):
            raise TaskError("Only the member's reviewer reviews their tasks.", 403)
        if r["status"] != "done":
            raise TaskError("This task isn't waiting for review.", 409)
        store.run("UPDATE tasks SET status = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                  "approved" if approve else "rejected", iso(), note[:1000], task_id)
        activity.record(store, r["user_id"], user["id"], "approved" if approve else "rejected", task_id, note=note[:1000])
        if not approve:
            ledger.record(store, r["user_id"], "revoke", r["points"], raw=True, task_id=task_id, item=r["title"],
                          note=note or f"rejected by {user['name']}")
    pts = f"{points(r['points']):g}"
    if approve:
        notify.send(store, r["user_id"], f"Approved: {r['title']}", note or f"Your {pts} points are locked in.", "/")
    else:
        notify.send(store, r["user_id"], f"Rejected: {r['title']}", note or f"{pts} points were taken back.", "/")
    return get(store, task_id)


def review_queue(store: Store, reviewer: dict) -> list[dict]:
    """Every task waiting for this reviewer, across the members they review, oldest check-off first."""
    return [to_dict(r) for r in store.all(
        "SELECT t.* FROM tasks t JOIN reviewers v ON v.user_id = t.user_id"
        " WHERE v.reviewer_id = ? AND t.status = 'done' ORDER BY t.done_at, t.id LIMIT 500", reviewer["id"])]


def spawn_next(store: Store, r) -> int | None:
    """Create the next occurrence of a repeating task, once, on the same member's list."""
    if not r["rrule"] or not r["due"] or r["spawned"]:
        return None
    due = recur.after(r["rrule"], parse_time(r["due"]), now(), zone(store, r["user_id"]))
    cur = store.run(
        "INSERT INTO tasks (user_id, title, notes, points, penalty, project, tags, due, rrule, created, created_by,"
        " series) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        r["user_id"], r["title"], r["notes"], r["points"], r["penalty"], r["project"], r["tags"], iso(due),
        r["rrule"], iso(), r["created_by"], r["series"] or r["id"])
    store.run("UPDATE tasks SET spawned = 1 WHERE id = ?", r["id"])
    from . import reminders
    reminders.copy_to_next(store, r, cur.lastrowid)  # the next round keeps this one's reminders
    return cur.lastrowid
