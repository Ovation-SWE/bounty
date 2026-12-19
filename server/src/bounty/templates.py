"""Templates: a named set of tasks to create again and again ("Weekly reset", "Trip packing").

A template keeps each task's fields, with its due time stored relative to when it was saved, in minutes
(`dueOffset`). Applying it creates open tasks due that long after the moment you apply it. A task that
was already overdue when saved keeps its time of day and lands within the next 24 hours, so applying a
template never creates a task that is overdue (and charged) straight away.

Templates never touch the ledger. Applying is retry-safe with an `idem_key`.

Sharing (`share`) gives another member their own copy, named "<name> (from <you>)": to someone who lets you offer
them tasks (members.may_offer) or shares a project with you. Nothing is created on their list until they apply it,
and later changes to either copy stay apart.
"""

import json
from datetime import datetime, timedelta

from . import tasks
from .access import owner_id
from .db import Store, iso, now as utcnow, parse_time
from .tasks import TaskError

FIELDS = ("title", "notes", "points", "penalty", "project", "tags", "repeat", "priority", "durationMin", "effort", "dread",
          "cue", "firstStep")
MAX_TASKS = 200


def to_dict(r) -> dict:
    ts = json.loads(r["tasks"])
    return {"id": r["id"], "name": r["name"], "tasks": ts, "count": len(ts), "created": r["created"]}


def list_templates(store: Store, user: dict) -> list[dict]:
    return [to_dict(r) for r in store.all("SELECT * FROM templates WHERE user_id IS ? ORDER BY name COLLATE NOCASE",
                                          owner_id(user))]


def _row(store: Store, user: dict, ref: str | int):
    """A template by id or by name."""
    uid = owner_id(user)
    r = None
    if isinstance(ref, int) or str(ref).isdigit():
        r = store.one("SELECT * FROM templates WHERE id = ? AND user_id IS ?", int(ref), uid)
    if not r:
        r = store.one("SELECT * FROM templates WHERE name = ? COLLATE NOCASE AND user_id IS ?", str(ref).strip(), uid)
    if not r:
        raise TaskError(f"No template {ref!r}.", 404)
    return r


def get(store: Store, user: dict, ref: str | int) -> dict:
    return to_dict(_row(store, user, ref))


def offset_minutes(due: str | None, at: datetime) -> int | None:
    if not due:
        return None
    m = round((parse_time(due) - at).total_seconds() / 60)
    return m if m >= 0 else m % 1440  # overdue: same time of day, within the next day


def fields_of(t: dict, at: datetime) -> dict:
    """A task (as tasks.to_dict gives it) as a template entry."""
    d = {k: t[k] for k in FIELDS if t.get(k) not in (None, "", [])}
    d["dueOffset"] = offset_minutes(t.get("due"), at)
    if d["dueOffset"] is None:
        d.pop("repeat", None)  # a repeat needs a due time
    return d


def save(store: Store, user: dict, name: str, task_ids: list[int] | None = None, project: str | None = None,
         replace: bool = False, at: datetime | None = None) -> dict:
    at = at or utcnow()
    name = " ".join(str(name or "").split())[:80]
    if not name:
        raise TaskError("Name the template.")
    if task_ids:
        rows = [tasks.get(store, int(i)) for i in task_ids]
        if any(t.get("userId") != owner_id(user) for t in rows):
            raise TaskError("You can only save your own tasks as a template.", 403)
    elif project is not None:
        rows = tasks.list_tasks(store, owner_id(user), "open", project, limit=MAX_TASKS)
    else:
        raise TaskError("Say which tasks: a project, or task ids.")
    if not rows:
        raise TaskError("There are no open tasks to save.")
    entries = [fields_of(t, at) for t in rows[:MAX_TASKS]]
    uid = owner_id(user)
    with store.tx():
        old = store.one("SELECT id FROM templates WHERE name = ? COLLATE NOCASE AND user_id IS ?", name, uid)
        if old and not replace:
            raise TaskError(f"There's already a template called {name}.", 409)
        if old:
            store.run("UPDATE templates SET tasks = ?, created = ? WHERE id = ?", json.dumps(entries), iso(at), old["id"])
            tid = old["id"]
        else:
            tid = store.run("INSERT INTO templates (user_id, name, tasks, created) VALUES (?, ?, ?, ?)",
                            uid, name, json.dumps(entries), iso(at)).lastrowid
    return get(store, user, tid)


def delete(store: Store, user: dict, ref: str | int) -> dict:
    r = _row(store, user, ref)
    store.run("DELETE FROM templates WHERE id = ?", r["id"])
    return {"ok": True, "id": r["id"], "name": r["name"]}


def share(store: Store, user: dict, ref: str | int, to) -> dict:
    from . import members, notify, sharing
    r = _row(store, user, ref)
    try:
        m = members.find(store, to, user)
    except members.AccessError as e:
        raise TaskError(str(e), 404) from None
    if m["id"] == owner_id(user):
        raise TaskError("It's your template already.")
    if not (members.may_offer(store, user["id"], m["id"]) or sharing.co_members(store, user["id"], m["id"])):
        raise TaskError(f"{m['name']} hasn't added you (and you share no project), so you can't send them templates.", 403)
    base = f"{r['name']} (from {user['name']})"[:76]
    name, n = base, 1
    while store.one("SELECT 1 FROM templates WHERE user_id = ? AND name = ? COLLATE NOCASE", m["id"], name):
        n += 1
        name = f"{base} {n}"
    tid = store.run("INSERT INTO templates (user_id, name, tasks, created) VALUES (?, ?, ?, ?)",
                    m["id"], name, r["tasks"], iso()).lastrowid
    notify.send(store, m["id"], f"{user['name']} shared a template: {r['name']}",
                f"{len(json.loads(r['tasks']))} tasks, saved as “{name}”. Nothing is added until you apply it.", "/#browse")
    return {"ok": True, "to": {"id": m["id"], "name": m["name"]}, "name": name, "id": tid}


def apply(store: Store, user: dict, ref: str | int, project: str | None = None, idem_key: str | None = None,
          at: datetime | None = None) -> dict:
    """Create the template's tasks, due relative to `at` (default now). Returns the template and the tasks."""
    at = at or utcnow()
    r = _row(store, user, ref)
    key = f"template:{owner_id(user)}:{idem_key[:100]}" if idem_key else None
    with store.tx():
        if key:
            seen = store.one("SELECT ref FROM import_keys WHERE key = ?", key)
            if seen:
                return {"template": to_dict(r), "tasks": [tasks.get(store, i) for i in json.loads(seen["ref"])],
                        "replayed": True}
        made = []
        for e in json.loads(r["tasks"]):
            data = {k: e[k] for k in FIELDS if k in e}
            if project is not None:
                data["project"] = project
            if e.get("dueOffset") is not None:
                data["due"] = iso(at + timedelta(minutes=e["dueOffset"]))
            made.append(tasks.create(store, user, data))
        if key:
            store.run("INSERT INTO import_keys (key, user_id, kind, ref, created) VALUES (?, ?, 'template', ?, ?)",
                      key, owner_id(user), json.dumps([t["id"] for t in made]), iso())
    return {"template": to_dict(r), "tasks": made, "replayed": False}

