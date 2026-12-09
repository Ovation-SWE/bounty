"""The inbox: capture a thought in one line, decide its points later.

    open --(owner files it with points)--> filed   (a normal open task now exists)
         --(owner discards it)-----------> discarded

Capture reads the line with `quick.parse_line` ("gym mon wed fri 6pm 40p #health"). A line that names its
points becomes a task straight away; any other line waits, and is read the same way when it is filed.
An inbox item is not a task: it has no points, never penalizes, and never touches the ledger.
Capture is retry-safe: the same `idem_key` adds the item once, so an offline queue can replay.
"""

from . import quick, recur, tasks
from .db import Store, iso, now
from .tasks import TaskError

MAX_TEXT = 300


def to_dict(r) -> dict:
    return {"id": r["id"], "text": r["text"], "status": r["status"], "taskId": r["task_id"],
            "created": r["created"], "decidedAt": r["decided_at"]}


def read_line(store: Store, text: str) -> dict:
    """What `quick.parse_line` makes of `text`, in the owner's timezone."""
    return quick.parse_line(text, now(), recur.zone(store.setting("timezone")))


def _row(store: Store, item_id: int):
    r = store.one("SELECT * FROM inbox WHERE id = ?", item_id)
    if not r:
        raise TaskError(f"No inbox item #{item_id}.", 404)
    return r


def add(store: Store, user: dict, text: str, idem_key: str | None = None, parse: bool = True) -> dict:
    """Capture a line. Returns the item, plus `task` when the line named its points and became a task."""
    text = " ".join(str(text or "").split())[:MAX_TEXT]
    if not text:
        raise TaskError("Type something to capture.")
    with store.tx():
        if idem_key:
            seen = store.one("SELECT * FROM inbox WHERE idem_key = ?", idem_key[:100])
            if seen:
                return {**to_dict(seen), "task": tasks.get(store, seen["task_id"]) if seen["task_id"] else None}
        cur = store.run("INSERT INTO inbox (text, idem_key, created) VALUES (?, ?, ?)",
                        text, idem_key[:100] if idem_key else None, iso())
        task = None
        if parse:
            read = read_line(store, text)
            if read["points"] and read["title"]:
                task = tasks.create(store, user, quick.task_fields(read))
                store.run("UPDATE inbox SET status = 'filed', task_id = ?, decided_at = ? WHERE id = ?",
                          task["id"], iso(), cur.lastrowid)
    return {**to_dict(_row(store, cur.lastrowid)), "task": task}


def list_items(store: Store, status: str = "open") -> list[dict]:
    if status not in ("open", "filed", "discarded"):
        raise TaskError("status must be open, filed or discarded.")
    return [to_dict(r) for r in store.all(
        "SELECT * FROM inbox WHERE status = ? ORDER BY id" if status == "open"
        else "SELECT * FROM inbox WHERE status = ? ORDER BY id DESC LIMIT 100", status)]


def file(store: Store, user: dict, item_id: int, data: dict, parse: bool = True) -> dict:
    """Turn an item into a task. `data` holds the task fields and wins over what the line says; the title
    defaults to the line with its due time, tags and so on taken out."""
    with store.tx():
        r = _row(store, item_id)
        if r["status"] != "open":
            raise TaskError(f"This item was already {r['status']}.", 409)
        read = quick.task_fields(read_line(store, r["text"])) if parse else {}
        read.pop("points", None)  # a line with points was filed when it was captured
        task = tasks.create(store, user, {"title": r["text"], **read, **data})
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
