"""Change requests: the owner can't quietly weaken a task that carries a penalty.

With a partner, an owner's edit that would ease a task's penalty needs the partner's approval:
    penalty lowered, due time moved later or cleared, repeat rule changed or removed, or the task deleted.
Those parts wait as a change request (pending -> approved | denied | cancelled | expired). Everything else in
the same edit (title, notes, a stricter penalty, an earlier due time...) applies at once.

A task is exposed while it is open, has a due time and a penalty, and the penalty hasn't been charged.
Not covered: no partner, tasks without a penalty, the partner's own edits, and the first 10 minutes of a task
the owner just made (typos). Spawned repeats and tasks the partner made get no grace.
"""

import json
from datetime import timedelta

from . import notify, recur, tasks
from .auth import has_partner
from .db import Store, iso, now, parse_time, points
from .tasks import TaskError

GRACE = timedelta(minutes=10)


def to_dict(r) -> dict:
    return {"id": r["id"], "taskId": r["task_id"], "title": r["title"], "kind": r["kind"],
            "payload": json.loads(r["payload"]), "summary": r["summary"], "status": r["status"],
            "note": r["note"], "created": r["created"], "decidedAt": r["decided_at"]}


def _change(store: Store, change_id: int):
    r = store.one("SELECT * FROM changes WHERE id = ?", change_id)
    if not r:
        raise TaskError(f"No change request #{change_id}.", 404)
    return r


def list_changes(store: Store, status: str | None = "pending") -> list[dict]:
    if status:
        rows = store.all("SELECT * FROM changes WHERE status = ? ORDER BY id DESC LIMIT 200", status)
    else:
        rows = store.all("SELECT * FROM changes ORDER BY id DESC LIMIT 200")
    return [to_dict(r) for r in rows]


def gated(store: Store, user: dict, r) -> bool:
    """Would this owner's weakening edit of task row `r` need the partner?"""
    if user["role"] != "owner" or not has_partner(store):
        return False
    if r["status"] != "open" or not r["due"] or r["penalty"] <= 0 or r["penalized"]:
        return False
    in_grace = (r["series"] is None and r["created_by"] == user["id"]
                and now() - parse_time(r["created"]) < GRACE)
    return not in_grace


def _local(store: Store, iso_time: str | None) -> str:
    if not iso_time:
        return "none"
    t = parse_time(iso_time).astimezone(recur.zone(store.setting("timezone")))
    return t.strftime("%a %d %b %H:%M")


def _request(store: Store, r, kind: str, payload: dict, parts: list[str]) -> dict:
    with store.tx():
        store.run("UPDATE changes SET status = 'cancelled', decided_at = ? WHERE task_id = ? AND status = 'pending'",
                  iso(), r["id"])  # a newer request replaces an older one for the same task
        cur = store.run("INSERT INTO changes (task_id, title, kind, payload, summary, created) VALUES (?, ?, ?, ?, ?, ?)",
                        r["id"], r["title"], kind, json.dumps(payload), "; ".join(parts), iso())
    notify.send(store, "partner", f"Change request: {r['title']}", "; ".join(parts), "/#review")
    return to_dict(_change(store, cur.lastrowid))


def edit(store: Store, user: dict, task_id: int, data: dict) -> tuple[dict, dict | None]:
    """Apply an edit, holding back the parts that need approval. Returns (task, change request or None)."""
    r = tasks._row(store, task_id)
    if not gated(store, user, r) or r["status"] != "open":
        return tasks.update(store, task_id, data), None
    d = tasks._clean(data, partial=True)
    held: dict = {}
    parts: list[str] = []
    if "penalty" in d:
        new = d["penalty"] if d["penalty"] is not None else d.get("points", r["points"]) // 2
        if new < r["penalty"]:
            held["penalty"] = data["penalty"]
            parts.append(f"penalty {points(r['penalty']):g} → {points(new):g}")
    if "due" in d and d["due"] != r["due"] and (d["due"] is None or parse_time(d["due"]) > parse_time(r["due"])):
        held["due"] = data["due"]
        parts.append(f"due {_local(store, r['due'])} → {_local(store, d['due'])}")
    if "rrule" in d and d["rrule"] != r["rrule"]:
        held["repeat"] = data["repeat"]
        parts.append(f"repeat {r['rrule'] or 'none'} → {d['rrule'] or 'none'}")
    safe = {k: v for k, v in data.items() if k not in held}
    task = tasks.update(store, task_id, safe) if safe else tasks.get(store, task_id)
    return task, _request(store, r, "edit", held, parts) if held else None


def delete(store: Store, user: dict, task_id: int) -> dict | None:
    """Delete a task, or ask the partner to. Returns the change request when it had to ask."""
    r = tasks._row(store, task_id)
    if gated(store, user, r):
        return _request(store, r, "delete", {}, ["delete the task"])
    tasks.delete(store, task_id)
    return None


def approve(store: Store, user: dict, change_id: int, note: str = "") -> dict:
    if user["role"] != "partner":
        raise TaskError("Only the accountability partner approves changes.", 403)
    with store.tx():
        c = _change(store, change_id)
        if c["status"] != "pending":
            raise TaskError(f"This request was already {c['status']}.", 409)
        t = store.one("SELECT * FROM tasks WHERE id = ?", c["task_id"]) if c["task_id"] else None
        if not t or t["status"] != "open" or t["penalized"]:
            raise TaskError("The task is no longer open or its penalty was already charged. Deny this, and "
                            "give a bonus if you want to waive the penalty.", 409)
        if c["kind"] == "delete":
            tasks.delete(store, c["task_id"])
        else:
            tasks.update(store, c["task_id"], json.loads(c["payload"]))
        store.run("UPDATE changes SET status = 'approved', note = ?, decided_at = ? WHERE id = ?",
                  note[:500], iso(), change_id)
    notify.send(store, "owner", f"Approved: {c['title']}", note or c["summary"], "/")
    return to_dict(_change(store, change_id))


def deny(store: Store, user: dict, change_id: int, note: str = "") -> dict:
    if user["role"] != "partner":
        raise TaskError("Only the accountability partner denies changes.", 403)
    with store.tx():
        c = _change(store, change_id)
        if c["status"] != "pending":
            raise TaskError(f"This request was already {c['status']}.", 409)
        store.run("UPDATE changes SET status = 'denied', note = ?, decided_at = ? WHERE id = ?",
                  note[:500], iso(), change_id)
    notify.send(store, "owner", f"Denied: {c['title']}", note or c["summary"], "/")
    return to_dict(_change(store, change_id))


def cancel(store: Store, user: dict, change_id: int) -> dict:
    if user["role"] != "owner":
        raise TaskError("Only the owner cancels their own requests.", 403)
    with store.tx():
        c = _change(store, change_id)
        if c["status"] != "pending":
            raise TaskError(f"This request was already {c['status']}.", 409)
        store.run("UPDATE changes SET status = 'cancelled', decided_at = ? WHERE id = ?", iso(), change_id)
    return to_dict(_change(store, change_id))


def expire_for_task(store: Store, task_id: int) -> None:
    """The penalty was charged before the partner decided: the open requests are moot."""
    store.run("UPDATE changes SET status = 'expired', decided_at = ? WHERE task_id = ? AND status = 'pending'",
              iso(), task_id)
