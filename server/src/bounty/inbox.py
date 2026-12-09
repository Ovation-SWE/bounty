"""The inbox: capture a thought in one line, decide its points later.

    open --(owner files it with points)--> filed   (a normal open task now exists)
         --(owner discards it)-----------> discarded

An inbox item is not a task: it has no points, never penalizes, and never touches the ledger.
Capture is retry-safe: the same `idem_key` adds the item once, so an offline queue can replay.
"""

from . import tasks
from .db import Store, iso
from .tasks import TaskError

MAX_TEXT = 300


def to_dict(r) -> dict:
    return {"id": r["id"], "text": r["text"], "status": r["status"], "taskId": r["task_id"],
            "created": r["created"], "decidedAt": r["decided_at"]}


def _row(store: Store, item_id: int):
    r = store.one("SELECT * FROM inbox WHERE id = ?", item_id)
    if not r:
        raise TaskError(f"No inbox item #{item_id}.", 404)
    return r


def add(store: Store, text: str, idem_key: str | None = None) -> dict:
    text = " ".join(str(text or "").split())[:MAX_TEXT]
    if not text:
        raise TaskError("Type something to capture.")
    with store.tx():
        if idem_key:
            seen = store.one("SELECT * FROM inbox WHERE idem_key = ?", idem_key[:100])
            if seen:
                return to_dict(seen)
        cur = store.run("INSERT INTO inbox (text, idem_key, created) VALUES (?, ?, ?)",
                        text, idem_key[:100] if idem_key else None, iso())
    return to_dict(_row(store, cur.lastrowid))


def list_items(store: Store, status: str = "open") -> list[dict]:
    if status not in ("open", "filed", "discarded"):
        raise TaskError("status must be open, filed or discarded.")
    return [to_dict(r) for r in store.all(
        "SELECT * FROM inbox WHERE status = ? ORDER BY id" if status == "open"
        else "SELECT * FROM inbox WHERE status = ? ORDER BY id DESC LIMIT 100", status)]


def file(store: Store, user: dict, item_id: int, data: dict) -> dict:
    """Turn an item into a task. `data` holds the task fields; the title defaults to the item's text."""
    with store.tx():
        r = _row(store, item_id)
        if r["status"] != "open":
            raise TaskError(f"This item was already {r['status']}.", 409)
        task = tasks.create(store, user, {"title": r["text"], **data})
        store.run("UPDATE inbox SET status = 'filed', task_id = ?, decided_at = ? WHERE id = ?",
                  task["id"], iso(), item_id)
    return {"item": to_dict(_row(store, item_id)), "task": task}


def discard(store: Store, item_id: int) -> dict:
    with store.tx():
        r = _row(store, item_id)
        if r["status"] != "open":
            raise TaskError(f"This item was already {r['status']}.", 409)
        store.run("UPDATE inbox SET status = 'discarded', decided_at = ? WHERE id = ?", iso(), item_id)
    return to_dict(_row(store, item_id))
