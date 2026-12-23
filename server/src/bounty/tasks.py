"""Tasks: create, edit, check off.

Every task belongs to one member (`user_id`) and pays into that member's wallet.

Lifecycle:
    open --(its member checks it off: points paid now)--> approved (finished; the member can undo it)
An open task past its due time is overdue; the scheduler charges its penalty once and records a failure, which the
member's accountability partner hears about (failures.py). `done` (awaiting review) and `rejected` are from before
partners replaced reviewers: old rows keep them, nothing new gets them.
A task is visible to its member and to nobody else (`visible`), except that the members of a shared project see the
tasks in it, read-only (sharing.py).

Where a task sits: a project (or none) and a section of it, and maybe a parent task (sub-tasks, up to
MAX_DEPTH levels; a sub-task always sits in its parent's project and section, and moves with it). Giving a
sub-task a different project or section takes it out from under its parent. Each task pays its own points:
finishing a parent leaves its sub-tasks open, and deleting one moves its sub-tasks up a level. `position`
orders tasks by hand within a project. Labels are `task_labels` (labels.py); `project` and `tags` keep the
names too. `due` is the deadline that can cost a penalty; `scheduled_at` is only when the member means to do it.
"""

import json

from . import activity, labels, ledger, members, projects, recur
from .db import Store, cents, iso, now, parse_time, points

EDITABLE = ("title", "notes", "points", "penalty", "project", "projectId", "section", "sectionId", "parentId", "tags",
            "labels", "priority", "scheduledAt", "durationMin", "due", "repeat", "effort", "dread", "cue", "firstStep")
PLACEMENT = ("project", "projectId", "section", "sectionId", "parentId")  # what POST /api/tasks/{id}/move takes
_PLACE_COLS = ("project", "project_id", "section", "section_id", "parent_id")
MAX_DEPTH = 4


class TaskError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def to_dict(r, at: str | None = None) -> dict:
    """`at`: the time now as `now().isoformat()`, when there are many rows to convert."""
    due = r["due"]
    tags = json.loads(r["tags"])
    return {
        "id": r["id"], "title": r["title"], "notes": r["notes"], "points": points(r["points"]),
        "penalty": points(r["penalty"]), "project": r["project"], "tags": tags,
        "due": due, "repeat": r["rrule"], "status": r["status"], "created": r["created"],
        "doneAt": r["done_at"], "reviewedAt": r["reviewed_at"], "reviewNote": r["review_note"],
        # stored times are UTC in one format, so they compare as text (as every query does)
        "overdue": bool(due and r["status"] == "open" and (
            due < (at or now().isoformat()) if due.endswith("+00:00") else parse_time(due) < now())),
        "penalized": bool(r["penalized"]), "series": r["series"], "offeredBy": r["offered_by"],
        "userId": r["user_id"], "projectId": r["project_id"], "sectionId": r["section_id"], "parentId": r["parent_id"],
        "labels": list(tags), "priority": r["priority"], "scheduledAt": r["scheduled_at"],
        "durationMin": r["duration_min"], "position": r["position"],
        "effort": r["effort_min"], "dread": r["dread"], "cue": r["cue"], "firstStep": r["first_step"],
        "workedMin": r["worked_min"],
        **({"given": given_dict(r["given"])} if "given" in r.keys() else {}),
    }


# Who an open task was given to and hasn't taken it yet (give.py): "offer:<id>:<name>", "post:<id>" or NULL.
GIVEN_SQL = ("COALESCE((SELECT 'offer:' || o.id || ':' || u.name FROM offers o JOIN users u ON u.id = o.user_id"
             " WHERE o.source_task_id = tasks.id AND o.status = 'pending' LIMIT 1),"
             " (SELECT 'post:' || p.id FROM posts p WHERE p.source_task_id = tasks.id AND p.status = 'open' LIMIT 1))"
             " AS given")


def given_dict(raw: str | None) -> dict | None:
    """{kind: "offer" | "post", id, to: their name, or "anyone" for a board post} from GIVEN_SQL's column."""
    if not raw:
        return None
    kind, rest = raw.split(":", 1)
    if kind == "post":
        return {"kind": "post", "id": int(rest), "to": "anyone"}
    oid, name = rest.split(":", 1)
    return {"kind": "offer", "id": int(oid), "to": name}


def get(store: Store, task_id: int) -> dict:
    r = store.one(f"SELECT *, {GIVEN_SQL} FROM tasks WHERE id = ?", task_id)
    if not r:
        raise TaskError(f"No task #{task_id}.", 404)
    return to_dict(r)


def _row(store: Store, task_id: int):
    r = store.one("SELECT * FROM tasks WHERE id = ?", task_id)
    if not r:
        raise TaskError(f"No task #{task_id}.", 404)
    return r


def visible(store: Store, viewer: dict, task_id: int):
    """The task's row, if `viewer` is its member. Anyone else gets the same 404 as for a task that doesn't exist."""
    r = store.one("SELECT * FROM tasks WHERE id = ?", task_id)
    if not r or not members.can_view(store, viewer, r["user_id"]):
        raise TaskError(f"No task #{task_id}.", 404)
    return r


def zone(store: Store, user_id: int | None):
    """A member's timezone (None: UTC)."""
    return recur.zone(store.user_setting(user_id, "timezone"))


def list_tasks(store: Store, user_id: int, status: str | None = None, project: str | None = None,
               tag: str | None = None, q: str | None = None, limit: int | None = 500, offset: int = 0,
               project_id: int | None = None, section_id: int | None = None, parent_id: int | None = None,
               priority: int | None = None, sort: str | None = None) -> list[dict]:
    """`project_id` 0 means no project. `sort`: due (default), position (by hand) or priority. `limit`: at most 1000,
    or None for all of them (sync.py; not offered over HTTP)."""
    sql, args = f"SELECT *, {GIVEN_SQL} FROM tasks WHERE user_id = ?", [user_id]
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
    if project_id is not None:
        sql += " AND project_id IS ?"
        args.append(project_id or None)
    if section_id is not None:
        sql += " AND section_id IS ?"
        args.append(section_id or None)
    if parent_id is not None:
        sql += " AND parent_id IS ?"
        args.append(parent_id or None)
    if priority is not None:
        sql += " AND priority = ?"
        args.append(priority)
    if tag:
        sql += (" AND id IN (SELECT tl.task_id FROM labels l JOIN task_labels tl ON tl.label_id = l.id"
                " WHERE l.user_id = ? AND l.name = ?)")
        args += [user_id, tag.lstrip("#@")]
    if q:  # a substring of the title or notes, as before; with the search index, whole words in comments too
        from . import filters
        words = filters.fts_query(q) if filters.has_fts(store) else None
        sql += " AND (title LIKE ? OR notes LIKE ?" + (" OR id IN (SELECT rowid FROM task_fts WHERE task_fts MATCH ?))"
                                                     if words else ")")
        args += [f"%{q}%", f"%{q}%", *([words] if words else [])]
    order = {"position": "position, id", "priority": "priority, due IS NULL, due, id"}.get(sort or "",
                                                                                         "due IS NULL, due, id DESC")
    sql += f" ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'done' THEN 1 ELSE 2 END, {order} LIMIT ? OFFSET ?"
    args += [-1 if limit is None else max(1, min(limit, 1000)), max(0, offset)]
    at = now().isoformat()
    return [to_dict(r, at) for r in store.all(sql, *args)]


def changed_since(store: Store, user_id: int, seq: int) -> tuple[list[dict], list[int]]:
    """(the member's active tasks changed after change number `seq`, ids of changed ones no longer active): sync.py."""
    ids = [r["task_id"] for r in store.all("SELECT task_id FROM task_log WHERE user_id = ? AND seq > ? ORDER BY seq",
                                           user_id, seq)]
    at = now().isoformat()
    rows = [to_dict(r, at) for r in store.all(
        f"SELECT *, {GIVEN_SQL} FROM tasks WHERE user_id = ? AND status IN ('open', 'done')"
        " AND id IN (SELECT task_id FROM task_log WHERE user_id = ? AND seq > ?)", user_id, user_id, seq)]
    active = {t["id"] for t in rows}
    return rows, [i for i in ids if i not in active]


def facets(store: Store, user_id: int) -> dict:
    """The member's project names (not archived) and label names, alphabetically."""
    return {"projects": [r["name"] for r in store.all(
                "SELECT name FROM projects WHERE user_id = ? AND archived = 0 ORDER BY name", user_id)],
            "tags": [r["name"] for r in store.all("SELECT name FROM labels WHERE user_id = ? ORDER BY name", user_id)]}


def _ref(v, what: str) -> int | None:
    """An id field: an int (or digits), or None / 0 / "" for none."""
    if v in (None, "", 0):
        return None
    if isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and v.isdigit())):
        raise TaskError(f"{what} must be an id or null.")
    return int(v)


def _when(v, what: str) -> str | None:
    if v in (None, ""):
        return None
    try:
        return iso(parse_time(str(v)))
    except ValueError:
        raise TaskError(f"Bad {what} {v!r}; use ISO 8601, e.g. 2026-12-24T18:00:00+01:00.") from None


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
        elif k in ("project", "section"):
            out[k] = " ".join(str(v or "").split())[:100]
        elif k in ("projectId", "sectionId", "parentId"):
            out[{"projectId": "project_id", "sectionId": "section_id", "parentId": "parent_id"}[k]] = _ref(v, k)
        elif k == "priority":
            if v is None:
                v = 4
            if isinstance(v, str) and v.lower().lstrip("p").isdigit():
                v = int(v.lower().lstrip("p"))
            if isinstance(v, bool) or v not in (1, 2, 3, 4):
                raise TaskError("Priority is 1 (highest) to 4 (none).")
            out[k] = int(v)
        elif k == "scheduledAt":
            out["scheduled_at"] = _when(v, "scheduled time")
        elif k == "durationMin":
            if v in (None, "", 0):
                out["duration_min"] = None
            elif isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 10080:
                raise TaskError("durationMin is minutes, from 1 to 10080 (a week).")
            else:
                out["duration_min"] = int(round(v))
        elif k in ("tags", "labels"):
            if isinstance(v, str):
                v = [t for t in v.replace(",", " ").split()]
            if not isinstance(v, (list, tuple)) and v is not None:
                raise TaskError(f"{k} is a list of names.")
            out["tags"] = json.dumps(sorted({labels.clean_name(t) for t in (v or []) if labels.clean_name(t)}))
        elif k == "effort":
            if v in (None, "", 0):
                out["effort_min"] = None
            elif isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 10080:
                raise TaskError("effort is minutes of work, from 1 to 10080 (a week).")
            else:
                out["effort_min"] = int(round(v))
        elif k == "dread":
            if v in (None, "", 0):
                out["dread"] = None
            elif isinstance(v, bool) or v not in (1, 2, 3, 4, 5):
                raise TaskError("dread is 1 (fine) to 5 (dreading it), or null.")
            else:
                out["dread"] = int(v)
        elif k == "cue":
            out["cue"] = " ".join(str(v or "").split())[:500]
        elif k == "firstStep":
            out["first_step"] = " ".join(str(v or "").split())[:200]
        elif k == "due":
            out[k] = _when(v, "due time")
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
    """Add a task to the user's own list. (Someone else's list takes an offer.)"""
    owner = members.target(store, user, member)
    d = _clean(data, partial=False)
    if d.get("rrule") and not d.get("due"):
        raise TaskError("A repeating task needs a due time to repeat from.")
    penalty = d.get("penalty")
    if penalty is None:
        penalty = d["points"] // 2
    task_id = insert(store, owner, d, penalty, user["id"])
    return get(store, task_id)


def insert(store: Store, user_id: int, d: dict, penalty: int, created_by: int | None,
           offered_by: str | None = None) -> int:
    """Insert an open task on `user_id`'s list from cleaned fields (see `_clean`); `penalty` is in hundredths.
    Projects, sections and labels named by name are made if the member doesn't have them yet."""
    with store.tx():
        p = _place(store, user_id, d, None)
        cur = store.run(
            "INSERT INTO tasks (user_id, title, notes, points, penalty, project, tags, due, rrule, created, created_by,"
            " offered_by, project_id, section_id, parent_id, priority, scheduled_at, duration_min, position,"
            " effort_min, dread, cue, first_step)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            user_id, d["title"], d.get("notes", ""), d["points"], penalty, p["project"], "[]",
            d.get("due"), d.get("rrule"), iso(), created_by, offered_by, p["project_id"], p["section_id"],
            p["parent_id"], d.get("priority") or 4, d.get("scheduled_at"), d.get("duration_min"),
            _next_position(store, user_id, p["project_id"]), d.get("effort_min"), d.get("dread"), d.get("cue", ""),
            d.get("first_step", ""))
        if d.get("tags", "[]") != "[]":
            labels.set_for_task(store, cur.lastrowid, user_id, json.loads(d["tags"]))
        activity.record(store, user_id, created_by, "created", cur.lastrowid, title=d["title"], offeredBy=offered_by)
    return cur.lastrowid


def _next_position(store: Store, user_id: int, project_id: int | None) -> int:
    return store.one("SELECT COALESCE(MAX(position), 0) + 1 AS p FROM tasks WHERE user_id = ? AND project_id IS ?",
                     user_id, project_id)["p"]


def _task_of(store: Store, user_id: int, task_id: int):
    r = store.one("SELECT * FROM tasks WHERE id = ? AND user_id = ? AND status != 'archived'", task_id, user_id)
    if not r:
        raise TaskError(f"No task #{task_id}.", 404)
    return r


def _descendants(store: Store, task_id: int) -> list[int]:
    return [r["id"] for r in store.all("""WITH RECURSIVE down(id, n) AS (
        SELECT id, 1 FROM tasks WHERE parent_id = ?
        UNION ALL SELECT t.id, down.n + 1 FROM tasks t JOIN down ON t.parent_id = down.id WHERE down.n < 50)
        SELECT id, n FROM down""", task_id)]


def _depth(store: Store, task_id: int) -> int:
    """1 for a top-level task, 2 for its sub-task, ..."""
    return store.one("""WITH RECURSIVE up(id, parent_id, n) AS (
        SELECT id, parent_id, 1 FROM tasks WHERE id = ?
        UNION ALL SELECT t.id, t.parent_id, up.n + 1 FROM tasks t JOIN up ON t.id = up.parent_id WHERE up.n < 50)
        SELECT MAX(n) AS n FROM up""", task_id)["n"] or 1


def _height(store: Store, task_id: int | None) -> int:
    """Levels in a task's subtree, itself included (1: no sub-tasks)."""
    if task_id is None:
        return 1
    return store.one("""WITH RECURSIVE down(id, n) AS (
        SELECT id, 1 FROM tasks WHERE id = ?
        UNION ALL SELECT t.id, down.n + 1 FROM tasks t JOIN down ON t.parent_id = down.id WHERE down.n < 50)
        SELECT MAX(n) AS n FROM down""", task_id)["n"]


def _place(store: Store, user_id: int, d: dict, r) -> dict:
    """Where a task goes, from the cleaned fields `d` and its current row `r` (None for a new task): the
    project, section and parent columns. Everything named must be `user_id`'s own, or a project shared with them
    (sharing.py); a section is named by name only if it exists there already, and a parent is always their own task."""
    from . import sharing
    cur_pid = r["project_id"] if r else None
    cur_sid = r["section_id"] if r else None
    pid, sid = cur_pid, cur_sid
    try:
        if "project_id" in d:
            pid = d["project_id"]
            if pid is not None:
                sharing.usable(store, user_id, pid)
        elif "project" in d:
            pid = _project_by_name(store, user_id, d["project"]) if d["project"] else None
        if pid != cur_pid:
            sid = None
        if "section_id" in d:
            sid = d["section_id"]
            if sid is not None:
                s = sharing.section_usable(store, user_id, sid)
                if "project_id" not in d and "project" not in d:
                    pid = s["project_id"]
                elif s["project_id"] != pid:
                    raise TaskError(f"Section #{sid} isn't in that project.")
        elif d.get("section"):
            shared = pid is not None and not store.one("SELECT 1 FROM projects WHERE id = ? AND user_id = ?", pid, user_id)
            s = projects.section_by_name(store, user_id, pid, d["section"], create=not shared)
            if s is None:
                raise TaskError(f"No section called {d['section']!r} in that project.")
            pid, sid = s["project_id"], s["id"]
        elif "section" in d:
            sid = None
    except projects.ProjectError as e:
        raise TaskError(str(e), e.status) from None

    parent = r["parent_id"] if r else None
    if "parent_id" in d:
        parent = d["parent_id"]
        if parent is not None:
            p = _task_of(store, user_id, parent)
            me = r["id"] if r else None
            if me is not None and (parent == me or parent in _descendants(store, me)):
                raise TaskError("A task can't be a sub-task of itself or of its own sub-tasks.")
            if _depth(store, parent) + _height(store, me) > MAX_DEPTH:
                raise TaskError(f"Sub-tasks go at most {MAX_DEPTH} levels deep.")
            pid, sid = p["project_id"], p["section_id"]
    elif parent is not None and (pid, sid) != (cur_pid, cur_sid):
        parent = None  # moved elsewhere: out from under its parent
    name = store.one("SELECT name FROM projects WHERE id = ?", pid)["name"] if pid is not None else ""
    return {"project_id": pid, "project": name, "section_id": sid, "parent_id": parent}


def _project_by_name(store: Store, user_id: int, name: str) -> int:
    """A project by name: the member's own, else one shared with them, else a new one of their own."""
    own = projects.by_name(store, user_id, name, create=False)
    if own:
        return own["id"]
    shared = store.one("SELECT p.id FROM project_members m JOIN projects p ON p.id = m.project_id WHERE m.user_id = ?"
                       " AND p.archived = 0 AND p.name = ? COLLATE NOCASE ORDER BY p.id LIMIT 1", user_id, name)
    return shared["id"] if shared else projects.by_name(store, user_id, name)["id"]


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
    cols = {k: v for k, v in d.items() if k not in _PLACE_COLS and k != "tags"}
    if "due" in cols and cols["due"] != r["due"]:
        cols["reminded"] = 0
        cols["overdue_noticed"] = 0
        if not r["penalized"] or cols["due"] is None:
            cols["penalized"] = 0
    with store.tx():
        moved = False
        if any(k in d for k in _PLACE_COLS):
            p = _place(store, r["user_id"], d, r)
            moved = (p["project_id"], p["section_id"], p["parent_id"]) != (r["project_id"], r["section_id"], r["parent_id"])
            if moved:
                cols.update(p)
                if p["project_id"] != r["project_id"]:
                    cols["position"] = _next_position(store, r["user_id"], p["project_id"])
        if cols:
            store.run(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", *cols.values(), task_id)
        if moved:  # sub-tasks go where their parent goes
            kids = _descendants(store, task_id)
            if kids:
                store.run(f"UPDATE tasks SET project_id = ?, project = ?, section_id = ? WHERE id IN"
                          f" ({', '.join('?' * len(kids))})", cols["project_id"], cols["project"], cols["section_id"],
                          *kids)
        if "tags" in d:
            labels.set_for_task(store, task_id, r["user_id"], json.loads(d["tags"]))
        if cols.get("due") and r["due"] and parse_time(cols["due"]) > parse_time(r["due"]):
            activity.record(store, r["user_id"], None, "postponed", task_id, **{"from": r["due"], "to": cols["due"]})
        elif cols.get("due") and r["due"] and parse_time(cols["due"]) < parse_time(r["due"]):
            activity.unpostpone(store, r["user_id"], task_id, r["due"], cols["due"])
        if {"due", "scheduled_at"} & cols.keys():
            from . import reminders
            reminders.retime_task(store, task_id)  # relative reminders follow the task's time
    return get(store, task_id)


def reorder(store: Store, task_id: int, index: int) -> None:
    """Put an open task at `index` (0 = first) among its open siblings: same project, section and parent."""
    r = _row(store, task_id)
    if not isinstance(index, int) or isinstance(index, bool):
        raise TaskError("index must be a whole number (0 = first).")
    projects.reorder(store, "tasks", "user_id = ? AND project_id IS ? AND section_id IS ? AND parent_id IS ?"
                     " AND status = 'open'", [r["user_id"], r["project_id"], r["section_id"], r["parent_id"]],
                     task_id, index)


def delete(store: Store, task_id: int) -> None:
    """Delete a task (archive it, if it has ledger history). Its sub-tasks move up a level and stay."""
    r = _row(store, task_id)
    with store.tx():
        store.run("UPDATE tasks SET parent_id = ? WHERE parent_id = ?", r["parent_id"], task_id)
        # an offer or a board post made from it (give.py) goes with it
        store.run("UPDATE offers SET status = 'withdrawn', decided_at = ? WHERE source_task_id = ? AND status = 'pending'",
                  iso(), task_id)
        store.run("UPDATE posts SET status = 'withdrawn', decided_at = ? WHERE source_task_id = ? AND status = 'open'",
                  iso(), task_id)
        used = store.one("SELECT 1 FROM entries WHERE task_id = ?", task_id)
        if used:
            store.run("UPDATE tasks SET status = 'archived' WHERE id = ?", task_id)
        else:
            store.run("DELETE FROM tasks WHERE id = ?", task_id)


def complete(store: Store, user: dict, task_id: int) -> dict:
    with store.tx():
        r = visible(store, user, task_id)
        if r["status"] != "open":
            raise TaskError("This task isn't open.", 409)
        store.run("UPDATE tasks SET status = 'approved', done_at = ?, reviewed_at = ? WHERE id = ?", iso(), iso(), task_id)
        ledger.record(store, r["user_id"], "earn", r["points"], raw=True, task_id=task_id, item=r["title"])
        activity.record(store, r["user_id"], user["id"], "completed", task_id, points=points(r["points"]))
        spawn_next(store, r)
    receipt(store, r)
    return get(store, task_id)


def receipt(store: Store, r) -> None:
    """Tell whoever gave a task (an offer, a board post) that it's finished. Good news only: a miss goes to the
    member's partner and nobody else (failures.py). Not for a task labelled `private`."""
    giver = r["created_by"]
    if giver in (None, r["user_id"]) or not members.get_user(store, giver):
        return
    from . import failures, notify
    if failures.is_private(store, r["id"]):
        return
    late = " (late)" if r["due"] and parse_time(r["due"]) < now() else ""
    notify.send(store, giver, f"{members.name_of(store, r['user_id'])} finished: {r['title']}",
                f"A task you gave them is done{late}.", "/#needs")


def undo(store: Store, user: dict, task_id: int) -> dict:
    with store.tx():
        r = visible(store, user, task_id)
        if r["status"] not in ("done", "approved"):
            raise TaskError("Only a task that is checked off can be undone.", 409)
        store.run("UPDATE tasks SET status = 'open', done_at = NULL, reviewed_at = NULL WHERE id = ?", task_id)
        ledger.record(store, r["user_id"], "revoke", r["points"], raw=True, task_id=task_id, item=r["title"],
                      note="undone")
        activity.record(store, r["user_id"], user["id"], "reopened", task_id)
    return get(store, task_id)


def spawn_next(store: Store, r) -> int | None:
    """Create the next occurrence of a repeating task, once, on the same member's list."""
    if not r["rrule"] or not r["due"] or r["spawned"]:
        return None
    old_due = parse_time(r["due"])
    due = recur.after(r["rrule"], old_due, now(), zone(store, r["user_id"]))
    scheduled = iso(parse_time(r["scheduled_at"]) + (due - old_due)) if r["scheduled_at"] else None
    cur = store.run(
        "INSERT INTO tasks (user_id, title, notes, points, penalty, project, tags, due, rrule, created, created_by,"
        " series, project_id, section_id, parent_id, priority, scheduled_at, duration_min, position,"
        " effort_min, dread, cue, first_step)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        r["user_id"], r["title"], r["notes"], r["points"], r["penalty"], r["project"], r["tags"], iso(due),
        r["rrule"], iso(), r["created_by"], r["series"] or r["id"], r["project_id"], r["section_id"], r["parent_id"],
        r["priority"], scheduled, r["duration_min"], r["position"], r["effort_min"], r["dread"], r["cue"],
        r["first_step"])
    labels.copy(store, r["id"], cur.lastrowid)
    store.run("UPDATE tasks SET spawned = 1 WHERE id = ?", r["id"])
    # The sub-tasks still open belong to the next round now.
    store.run("UPDATE tasks SET parent_id = ? WHERE parent_id = ? AND status = 'open'", cur.lastrowid, r["id"])
    from . import reminders
    reminders.copy_to_next(store, r, cur.lastrowid)  # the next round keeps this one's reminders
    return cur.lastrowid
