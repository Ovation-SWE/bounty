"""Change requests: a member can't quietly weaken a task that carries a penalty.

With a reviewer, a member's edit that would ease a penalty on their own task needs the reviewer's approval:
    penalty lowered, due time moved later or cleared, repeat rule changed or removed, or the task deleted.
Those parts wait as a change request (pending -> approved | denied | cancelled | expired). Everything else in
the same edit (title, notes, a stricter penalty, an earlier due time...) applies at once.

A task is exposed while it is open, has a due time and a penalty, and the penalty hasn't been charged.
Inside the task's rescue window (recovery.py: up to `rescueHours` after it fell due, the penalty not yet charged),
moving its due time to a time still to come is a re-plan, not easing: it applies at once.
Not covered: members without a reviewer, tasks without a penalty, the reviewer's own edits, and the first
10 minutes of a task the member just made (typos). Spawned repeats and tasks the reviewer made get no grace.

Every request belongs to the task's member (`user_id`); only that member's reviewer decides it, and only the
member cancels it. Task edits and deletes go through here, not `tasks.update` / `tasks.delete`.
"""

import json
from datetime import timedelta

from . import activity, members, notify, tasks
from .db import Store, iso, now, parse_time, points
from .tasks import TaskError

GRACE = timedelta(minutes=10)


def to_dict(r) -> dict:
    return {"id": r["id"], "taskId": r["task_id"], "title": r["title"], "kind": r["kind"],
            "payload": json.loads(r["payload"]), "summary": r["summary"], "status": r["status"],
            "note": r["note"], "created": r["created"], "decidedAt": r["decided_at"], "userId": r["user_id"]}


def _change(store: Store, change_id: int):
    r = store.one("SELECT * FROM changes WHERE id = ?", change_id)
    if not r:
        raise TaskError(f"No change request #{change_id}.", 404)
    return r


def _visible(store: Store, user: dict, change_id: int):
    r = store.one("SELECT * FROM changes WHERE id = ?", change_id)
    if not r or not members.can_view(store, user, r["user_id"]):
        raise TaskError(f"No change request #{change_id}.", 404)
    return r


def list_changes(store: Store, user: dict, status: str | None = "pending", member: int | None = None) -> list[dict]:
    """`member`'s requests (yourself, or someone you review); without it, yours and those waiting on you."""
    if member is not None:
        ids = [members.target(store, user, member)]
    else:
        ids = [user["id"], *members.reviewee_ids(store, user["id"])]
    sql = f"SELECT * FROM changes WHERE user_id IN ({', '.join('?' * len(ids))})"
    args: list = list(ids)
    if status:
        sql += " AND status = ?"
        args.append(status)
    return [to_dict(r) for r in store.all(sql + " ORDER BY id DESC LIMIT 200", *args)]


def gated(store: Store, user: dict, r) -> bool:
    """Would this member's weakening edit of task row `r` need their reviewer?"""
    if r["user_id"] != user["id"] or not members.has_reviewer(store, user["id"]):
        return False
    if r["status"] != "open" or not r["due"] or r["penalty"] <= 0 or r["penalized"]:
        return False
    in_grace = (r["series"] is None and r["created_by"] == user["id"]
                and now() - parse_time(r["created"]) < GRACE)
    return not in_grace


def _local(store: Store, user_id: int, iso_time: str | None) -> str:
    if not iso_time:
        return "none"
    t = parse_time(iso_time).astimezone(tasks.zone(store, user_id))
    return t.strftime("%a %d %b %H:%M")


def _request(store: Store, r, kind: str, payload: dict, parts: list[str]) -> dict:
    with store.tx():
        store.run("UPDATE changes SET status = 'cancelled', decided_at = ? WHERE task_id = ? AND status = 'pending'",
                  iso(), r["id"])  # a newer request replaces an older one for the same task
        cur = store.run("INSERT INTO changes (user_id, task_id, title, kind, payload, summary, created)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        r["user_id"], r["id"], r["title"], kind, json.dumps(payload), "; ".join(parts), iso())
        activity.record(store, r["user_id"], r["user_id"], "change_requested", r["id"], change=kind, summary="; ".join(parts))
    notify.send(store, members.reviewer_of(store, r["user_id"]), f"Change request: {r['title']}", "; ".join(parts),
                "/#review")
    return to_dict(_change(store, cur.lastrowid))


def edit(store: Store, user: dict, task_id: int, data: dict) -> tuple[dict, dict | None]:
    """Apply an edit, holding back the parts that need approval. Returns (task, change request or None)."""
    r = tasks.visible(store, user, task_id)
    if not gated(store, user, r) or r["status"] != "open":
        return activity.edited(store, user, r, tasks.update(store, task_id, data)), None
    d = tasks._clean(data, partial=True)
    held: dict = {}
    parts: list[str] = []
    if "penalty" in d:
        new = d["penalty"] if d["penalty"] is not None else d.get("points", r["points"]) // 2
        if new < r["penalty"]:
            held["penalty"] = data["penalty"]
            parts.append(f"penalty {points(r['penalty']):g} → {points(new):g}")
    from . import recovery
    rescued = (recovery.in_rescue(store, r) and d.get("due") is not None and parse_time(d["due"]) > now())
    if ("due" in d and d["due"] != r["due"] and not rescued
            and (d["due"] is None or parse_time(d["due"]) > parse_time(r["due"]))):
        held["due"] = data["due"]
        parts.append(f"due {_local(store, r['user_id'], r['due'])} → {_local(store, r['user_id'], d['due'])}")
    if "rrule" in d and d["rrule"] != r["rrule"]:
        held["repeat"] = data["repeat"]
        parts.append(f"repeat {r['rrule'] or 'none'} → {d['rrule'] or 'none'}")
    safe = {k: v for k, v in data.items() if k not in held}
    task = tasks.update(store, task_id, safe) if safe else tasks.get(store, task_id)
    activity.edited(store, user, r, task)
    return task, _request(store, r, "edit", held, parts) if held else None


def delete(store: Store, user: dict, task_id: int) -> dict | None:
    """Delete a task, or ask the reviewer to. Returns the change request when it had to ask."""
    r = tasks.visible(store, user, task_id)
    if gated(store, user, r):
        return _request(store, r, "delete", {}, ["delete the task"])
    tasks.delete(store, task_id)
    activity.record(store, r["user_id"], user["id"], "deleted", task_id, title=r["title"])
    return None


def _decidable(store: Store, user: dict, change_id: int, verb: str):
    c = _visible(store, user, change_id)
    if not members.reviews(store, user["id"], c["user_id"]):
        raise TaskError(f"Only the member's reviewer {verb} their change requests.", 403)
    if c["status"] != "pending":
        raise TaskError(f"This request was already {c['status']}.", 409)
    return c


def approve(store: Store, user: dict, change_id: int, note: str = "") -> dict:
    with store.tx():
        c = _decidable(store, user, change_id, "approves")
        t = store.one("SELECT * FROM tasks WHERE id = ?", c["task_id"]) if c["task_id"] else None
        if not t or t["status"] != "open" or t["penalized"]:
            raise TaskError("The task is no longer open or its penalty was already charged. Deny this, and "
                            "give a bonus if you want to waive the penalty.", 409)
        if c["kind"] == "delete":
            tasks.delete(store, c["task_id"])
            activity.record(store, c["user_id"], user["id"], "deleted", c["task_id"], title=t["title"])
        else:
            activity.edited(store, user, t, tasks.update(store, c["task_id"], json.loads(c["payload"])))
        store.run("UPDATE changes SET status = 'approved', note = ?, decided_at = ? WHERE id = ?",
                  note[:500], iso(), change_id)
    notify.send(store, c["user_id"], f"Approved: {c['title']}", note or c["summary"], "/")
    return to_dict(_change(store, change_id))


def deny(store: Store, user: dict, change_id: int, note: str = "") -> dict:
    with store.tx():
        c = _decidable(store, user, change_id, "denies")
        store.run("UPDATE changes SET status = 'denied', note = ?, decided_at = ? WHERE id = ?",
                  note[:500], iso(), change_id)
    notify.send(store, c["user_id"], f"Denied: {c['title']}", note or c["summary"], "/")
    return to_dict(_change(store, change_id))


def cancel(store: Store, user: dict, change_id: int) -> dict:
    with store.tx():
        c = _visible(store, user, change_id)
        if c["user_id"] != user["id"]:
            raise TaskError("Only the member who asked cancels a request.", 403)
        if c["status"] != "pending":
            raise TaskError(f"This request was already {c['status']}.", 409)
        store.run("UPDATE changes SET status = 'cancelled', decided_at = ? WHERE id = ?", iso(), change_id)
    return to_dict(_change(store, change_id))


def expire_for_task(store: Store, task_id: int) -> None:
    """The penalty was charged before the reviewer decided: the open requests are moot."""
    store.run("UPDATE changes SET status = 'expired', decided_at = ? WHERE task_id = ? AND status = 'pending'",
              iso(), task_id)
