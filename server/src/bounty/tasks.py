"""Tasks: create, edit, check off, review.

Every task belongs to one member (`user_id`) and pays into that member's wallet.

Lifecycle:
    open --(its member checks it off: points paid now)--> done --(their reviewer approves)--> approved
                                                            \\--(reviewer rejects: points taken back)--> rejected
Without a reviewer, checking a task off goes straight to approved.
The member can undo a check-off while it awaits review (or any time, without a reviewer).
An open task past its due time is overdue; the scheduler charges its penalty once.
A task is visible to its member and their reviewer, and to nobody else (`visible`).

Where a task sits: a project (or none) and a section of it, and maybe a parent task (sub-tasks, up to
MAX_DEPTH levels; a sub-task always sits in its parent's project and section, and moves with it). Giving a
sub-task a different project or section takes it out from under its parent. Each task pays its own points:
finishing a parent leaves its sub-tasks open, and deleting one moves its sub-tasks up a level. `position`
orders tasks by hand within a project. Labels are `task_labels` (labels.py); `project` and `tags` keep the
names too. `due` is the deadline that can cost a penalty; `scheduled_at` is only when the member means to do it.
"""

import json

from . import activity, labels, ledger, members, notify, projects, recur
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


def to_dict(r) -> dict:
    due = r["due"]
    tags = json.loads(r["tags"])
    return {
        "id": r["id"], "title": r["title"], "notes": r["notes"], "points": points(r["points"]),
        "penalty": points(r["penalty"]), "project": r["project"], "tags": tags,
        "due": due, "repeat": r["rrule"], "status": r["status"], "created": r["created"],
        "doneAt": r["done_at"], "reviewedAt": r["reviewed_at"], "reviewNote": r["review_note"],
        "overdue": bool(due and r["status"] == "open" and parse_time(due) < now()),
        "penalized": bool(r["penalized"]), "series": r["series"], "offeredBy": r["offered_by"],
        "userId": r["user_id"], "projectId": r["project_id"], "sectionId": r["section_id"], "parentId": r["parent_id"],
        "labels": list(tags), "priority": r["priority"], "scheduledAt": r["scheduled_at"],
        "durationMin": r["duration_min"], "position": r["position"],
        "effort": r["effort_min"], "dread": r["dread"], "cue": r["cue"], "firstStep": r["first_step"],
        "workedMin": r["worked_min"],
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
               tag: str | None = None, q: str | None = None, limit: int = 500, offset: int = 0,
               project_id: int | None = None, section_id: int | None = None, parent_id: int | None = None,
               priority: int | None = None, sort: str | None = None) -> list[dict]:
    """`project_id` 0 means no project. `sort`: due (default), position (by hand) or priority."""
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
    args += [max(1, min(limit, 1000)), max(0, offset)]
    return [to_dict(r) for r in store.all(sql, *args)]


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
    project, section and parent columns. Everything named must be `user_id`'s own."""
    cur_pid = r["project_id"] if r else None
    cur_sid = r["section_id"] if r else None
    pid, sid = cur_pid, cur_sid
    try:
        if "project_id" in d:
            pid = d["project_id"]
            if pid is not None:
                projects.owned(store, user_id, pid)
        elif "project" in d:
            pid = projects.by_name(store, user_id, d["project"])["id"] if d["project"] else None
        if pid != cur_pid:
            sid = None
        if "section_id" in d:
            sid = d["section_id"]
            if sid is not None:
                s = projects.section_owned(store, user_id, sid)
                if "project_id" not in d and "project" not in d:
                    pid = s["project_id"]
                elif s["project_id"] != pid:
                    raise TaskError(f"Section #{sid} isn't in that project.")
        elif d.get("section"):
            s = projects.section_by_name(store, user_id, pid, d["section"])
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
    if r["status"] == "done":
        raise TaskError("This task is waiting for review; undo it first.", 409)
    with store.tx():
        store.run("UPDATE tasks SET parent_id = ? WHERE parent_id = ?", r["parent_id"], task_id)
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
