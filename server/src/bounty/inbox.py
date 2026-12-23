"""The inbox: capture a thought in one line, decide its points later. Each member has their own.

    open --(the member files it with points)--> filed   (a normal open task now exists)
         --(the member discards it)-----------> discarded

Capture reads the line with `quick.parse_line` ("gym mon wed fri 6pm 40p #health"). A line that names its
points becomes a task straight away; any other line waits, and is read the same way when it is filed.
An inbox item is not a task: it has no points, never penalizes, and never touches the ledger.
Capture is retry-safe: the same `idem_key` adds the item once, so an offline queue can replay.
"""

from datetime import datetime, timedelta

from . import quick, tasks
from .db import Store, iso, now, parse_time
from .tasks import TaskError

MAX_TEXT = 300
MAX_AGE_DAYS = 30


def to_dict(r) -> dict:
    return {"id": r["id"], "text": r["text"], "status": r["status"], "taskId": r["task_id"],
            "created": r["created"], "decidedAt": r["decided_at"]}


def read_line(store: Store, user: dict, text: str, when: datetime | None = None) -> dict:
    """What `quick.parse_line` makes of `text`, in the member's timezone, as of `when` (default: now). A `+Name`
    is looked up (give.who): `toId` and `toName`, or `toError` saying why it can't go to them."""
    out = quick.parse_line(text, when or now(), tasks.zone(store, user["id"]))
    from . import suggest
    out["suggested"] = None if out.get("points") else suggest.like(store, user["id"], out.get("title") or "")
    if out.get("to"):
        from . import give
        out.update(give.who(store, user, out["to"]))
    return out


def captured_at(at: str | None) -> datetime:
    """When a line was typed. A queued capture arrives later, but "tomorrow" means the day after it was typed.
    Times in the future, or more than a month old, are not believed."""
    if not at:
        return now()
    try:
        t = parse_time(str(at))
    except ValueError:
        raise TaskError(f"Bad capture time {at!r}; use ISO 8601.") from None
    return t if now() - timedelta(days=MAX_AGE_DAYS) <= t <= now() else now()


def _row(store: Store, user: dict, item_id: int):
    r = store.one("SELECT * FROM inbox WHERE id = ? AND user_id = ?", item_id, user["id"])
    if not r:
        raise TaskError(f"No inbox item #{item_id}.", 404)
    return r


def add(store: Store, user: dict, text: str, idem_key: str | None = None, parse: bool = True,
        at: str | None = None) -> dict:
    """Capture a line. Returns the item, plus `task` when the line named its points and became a task.
    `at` is when it was typed, for a capture that was queued offline. A line for someone else (`+Sam`, `+anyone`)
    becomes your task and is given to them (give.py): `offer` or `post`. One that can't be given (no such member,
    they haven't added you, a repeat) waits in the inbox as typed."""
    when = captured_at(at)
    text = " ".join(str(text or "").split())[:MAX_TEXT]
    if not text:
        raise TaskError("Type something to capture.")
    with store.tx():
        if idem_key:
            seen = store.one("SELECT * FROM inbox WHERE idem_key = ?", idem_key[:100])
            if seen:
                if seen["user_id"] != user["id"]:
                    raise TaskError("That idem_key was already used for another capture.", 409)
                return {**to_dict(seen), "task": tasks.get(store, seen["task_id"]) if seen["task_id"] else None}
        cur = store.run("INSERT INTO inbox (user_id, text, idem_key, created) VALUES (?, ?, ?, ?)",
                        user["id"], text, idem_key[:100] if idem_key else None, iso(when))
        task = None
        if parse:
            read = read_line(store, user, text, when)
            if read.get("to") and (read.get("toError") or read.get("repeat")):
                read["points"] = None  # it can't go to them: the line waits here, +name and all
            if read["points"] and read["title"]:
                try:
                    task = tasks.create(store, user, quick.task_fields(read))
                except TaskError:  # e.g. a /section in no project: the line waits here instead of being lost
                    return {**to_dict(_row(store, user, cur.lastrowid)), "task": None}
                store.run("UPDATE inbox SET status = 'filed', task_id = ?, decided_at = ? WHERE id = ?",
                          task["id"], iso(), cur.lastrowid)
                if read.get("to"):
                    from . import give
                    body = {"to": "anyone" if read["toId"] is None else read["toId"],
                            "idem_key": f"capture:{cur.lastrowid}"}
                    if read.get("penalty"):
                        body["penalty"] = read["penalty"]
                    try:
                        gift = give.give(store, user, task["id"], body)
                    except TaskError as e:  # it stays your task; say why it wasn't given
                        return {**to_dict(_row(store, user, cur.lastrowid)), "task": task, "giveError": str(e)}
                    return {**to_dict(_row(store, user, cur.lastrowid)), **gift}
    return {**to_dict(_row(store, user, cur.lastrowid)), "task": task}


def list_items(store: Store, user_id: int, status: str = "open") -> list[dict]:
    if status not in ("open", "filed", "discarded"):
        raise TaskError("status must be open, filed or discarded.")
    items = [to_dict(r) for r in store.all(
        "SELECT * FROM inbox WHERE user_id = ? AND status = ? ORDER BY id" if status == "open"
        else "SELECT * FROM inbox WHERE user_id = ? AND status = ? ORDER BY id DESC LIMIT 100", user_id, status)]
    if status == "open":  # each line's suggested points, from the member's own past tasks (suggest.py)
        from . import suggest
        tz = tasks.zone(store, user_id)
        titles = [quick.parse_line(i["text"], now(), tz).get("title") or i["text"] for i in items]
        for i, s in zip(items, suggest.like_many(store, user_id, titles)):
            i["suggested"] = s
    return items


def file(store: Store, user: dict, item_id: int, data: dict, parse: bool = True) -> dict:
    """Turn an item into a task. `data` holds the task fields and wins over what the line says; the title
    defaults to the line with its due time, tags and so on taken out."""
    with store.tx():
        r = _row(store, user, item_id)
        if r["status"] != "open":
            raise TaskError(f"This item was already {r['status']}.", 409)
        read = quick.task_fields(read_line(store, user, r["text"])) if parse else {}
        read.pop("points", None)  # a line with points was filed when it was captured
        task = tasks.create(store, user, {"title": r["text"], **read, **data})
        store.run("UPDATE inbox SET status = 'filed', task_id = ?, decided_at = ? WHERE id = ?",
                  task["id"], iso(), item_id)
    return {"item": to_dict(_row(store, user, item_id)), "task": task}


def discard(store: Store, user: dict, item_id: int) -> dict:
    with store.tx():
        r = _row(store, user, item_id)
        if r["status"] != "open":
            raise TaskError(f"This item was already {r['status']}.", 409)
        store.run("UPDATE inbox SET status = 'discarded', decided_at = ? WHERE id = ?", iso(), item_id)
    return to_dict(_row(store, user, item_id))
