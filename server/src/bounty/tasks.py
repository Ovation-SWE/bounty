"""Tasks: create, edit, check off, review.

Lifecycle:
    open --(owner checks it off: points paid now)--> done --(partner approves)--> approved
                                                       \\--(partner rejects: points taken back)--> rejected
Without a partner, checking a task off goes straight to approved.
The owner can undo a check-off while it awaits review (or any time, without a partner).
An open task past its due time is overdue; the scheduler charges its penalty once.
"""

import json

from . import ledger, notify, recur
from .auth import has_partner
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
    }


def get(store: Store, task_id: int) -> dict:
    r = store.one("SELECT * FROM tasks WHERE id = ?", task_id)
    if not r:
        raise TaskError(f"No task #{task_id}.", 404)
    return to_dict(r)


def _row(store: Store, task_id: int):
    r = store.one("SELECT * FROM tasks WHERE id = ?", task_id)
    if not r:
        raise TaskError(f"No task #{task_id}.", 404)
    return r


def list_tasks(store: Store, status: str | None = None, project: str | None = None, tag: str | None = None,
               q: str | None = None, limit: int = 500, offset: int = 0) -> list[dict]:
    sql, args = "SELECT * FROM tasks WHERE 1=1", []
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


def facets(store: Store) -> dict:
    projects = [r["project"] for r in store.all(
        "SELECT DISTINCT project FROM tasks WHERE project != '' AND status != 'archived' ORDER BY project")]
    tags = [r["value"] for r in store.all(
        "SELECT DISTINCT j.value FROM tasks, json_each(tasks.tags) j WHERE tasks.status != 'archived' ORDER BY j.value")]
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


def create(store: Store, user: dict, data: dict) -> dict:
    d = _clean(data, partial=False)
    if d.get("rrule") and not d.get("due"):
        raise TaskError("A repeating task needs a due time to repeat from.")
    penalty = d.get("penalty")
    if penalty is None:
        penalty = d["points"] // 2
    task_id = insert(store, d, penalty, user["id"])
    if user["role"] == "partner":
        notify.send(store, "owner", f"New bounty: {d['title']}", f"{points(d['points']):g} points", "/")
    return get(store, task_id)


def insert(store: Store, d: dict, penalty: int, created_by: int | None, offered_by: str | None = None) -> int:
    """Insert an open task from cleaned fields (see `_clean`); `penalty` is in hundredths."""
    cur = store.run(
        "INSERT INTO tasks (title, notes, points, penalty, project, tags, due, rrule, created, created_by, offered_by)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        d["title"], d.get("notes", ""), d["points"], penalty, d.get("project", ""), d.get("tags", "[]"),
        d.get("due"), d.get("rrule"), iso(), created_by, offered_by)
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
    if user["role"] != "owner":
        raise TaskError("Only the owner checks tasks off; the partner reviews them.", 403)
    partner = has_partner(store)
    with store.tx():
        r = _row(store, task_id)
        if r["status"] != "open":
            raise TaskError("This task isn't open.", 409)
        status = "done" if partner else "approved"
        store.run("UPDATE tasks SET status = ?, done_at = ?, reviewed_at = ? WHERE id = ?",
                  status, iso(), None if partner else iso(), task_id)
        ledger.record(store, "earn", r["points"], raw=True, task_id=task_id, item=r["title"])
        spawn_next(store, r)
    if partner:
        notify.send(store, "partner", f"Review: {r['title']}",
                    f"Checked off for {points(r['points']):g} points. Approve or reject it.", f"/#review-{task_id}")
    return get(store, task_id)


def undo(store: Store, user: dict, task_id: int) -> dict:
    if user["role"] != "owner":
        raise TaskError("Only the owner can undo a check-off.", 403)
    with store.tx():
        r = _row(store, task_id)
        if not (r["status"] == "done" or (r["status"] == "approved" and not has_partner(store))):
            raise TaskError("Only a task that is checked off and not yet reviewed can be undone.", 409)
        store.run("UPDATE tasks SET status = 'open', done_at = NULL, reviewed_at = NULL WHERE id = ?", task_id)
        ledger.record(store, "revoke", r["points"], raw=True, task_id=task_id, item=r["title"], note="undone")
    return get(store, task_id)


def review(store: Store, user: dict, task_id: int, approve: bool, note: str = "") -> dict:
    if user["role"] != "partner":
        raise TaskError("Only the accountability partner reviews tasks.", 403)
    with store.tx():
        r = _row(store, task_id)
        if r["status"] != "done":
            raise TaskError("This task isn't waiting for review.", 409)
        store.run("UPDATE tasks SET status = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                  "approved" if approve else "rejected", iso(), note[:1000], task_id)
        if not approve:
            ledger.record(store, "revoke", r["points"], raw=True, task_id=task_id, item=r["title"],
                          note=note or "rejected by partner")
    pts = f"{points(r['points']):g}"
    if approve:
        notify.send(store, "owner", f"Approved: {r['title']}", note or f"Your {pts} points are locked in.", "/")
    else:
        notify.send(store, "owner", f"Rejected: {r['title']}", note or f"{pts} points were taken back.", "/")
    return get(store, task_id)


def spawn_next(store: Store, r) -> int | None:
    """Create the next occurrence of a repeating task, once."""
    if not r["rrule"] or not r["due"] or r["spawned"]:
        return None
    due = recur.after(r["rrule"], parse_time(r["due"]), now(), recur.zone(store.setting("timezone")))
    cur = store.run(
        "INSERT INTO tasks (title, notes, points, penalty, project, tags, due, rrule, created, created_by, series)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        r["title"], r["notes"], r["points"], r["penalty"], r["project"], r["tags"], iso(due), r["rrule"], iso(),
        r["created_by"], r["series"] or r["id"])
    store.run("UPDATE tasks SET spawned = 1 WHERE id = ?", r["id"])
    return cur.lastrowid
