"""Projects and their sections. Each member has their own. An owner may share one with other members, who can then
put their own tasks in it (sharing.py); only the owner changes the project itself.

A project may sit inside another (sub-projects, up to MAX_DEPTH levels), be a favorite (listed first), and be
archived once nothing in it is open. A section splits one project into ordered groups. A task may have no
project (the web app lists those as "No project"; Bounty's Inbox is captured lines, see inbox.py). Deleting
a project leaves its tasks with no project and moves its sub-projects up a level;
deleting a section leaves its tasks in the project. Tasks are never deleted with them: they may carry points.

Task placement (which project, section and parent a task has) lives in tasks.py; the routes here include
`POST /api/tasks/{id}/move`, which goes through edits.py like every other task edit.
"""

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Body, Depends, Request

from . import members
from .db import Store, iso
from .web import answer

MAX_DEPTH = 4
COLORS = ("", "red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "grey")


class ProjectError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def to_dict(r) -> dict:
    return {"id": r["id"], "name": r["name"], "parentId": r["parent_id"], "color": r["color"],
            "favorite": bool(r["favorite"]), "archived": bool(r["archived"]), "position": r["position"],
            "userId": r["user_id"], "created": r["created"],
            "layout": r["layout"] if "layout" in r.keys() else "list"}


def section_dict(r) -> dict:
    return {"id": r["id"], "projectId": r["project_id"], "name": r["name"], "position": r["position"],
            "userId": r["user_id"]}


# --- lookups (also used by tasks.py to place a task) --------------------------------------------------

def owned(store: Store, user_id: int, project_id: int):
    """The project, if it is `user_id`'s; anyone else's looks the same as one that doesn't exist."""
    r = store.one("SELECT * FROM projects WHERE id = ? AND user_id = ?", project_id, user_id)
    if not r:
        raise ProjectError(f"No project #{project_id}.", 404)
    return r


def by_name(store: Store, user_id: int, name: str, create: bool = True):
    """A member's project by name (an exact match first, then ignoring case); made if missing and `create`."""
    r = (store.one("SELECT * FROM projects WHERE user_id = ? AND name = ?", user_id, name)
         or store.one("SELECT * FROM projects WHERE user_id = ? AND name = ? COLLATE NOCASE ORDER BY id LIMIT 1",
                      user_id, name))
    if r or not create:
        return r
    return store.one("SELECT * FROM projects WHERE id = ?", _insert(store, user_id, name, None, "", False))


def section_owned(store: Store, user_id: int, section_id: int):
    r = store.one("SELECT * FROM sections WHERE id = ? AND user_id = ?", section_id, user_id)
    if not r:
        raise ProjectError(f"No section #{section_id}.", 404)
    return r


def section_by_name(store: Store, user_id: int, project_id: int | None, name: str, create: bool = True):
    """A section by name in a project. Without a project: the member's one section with that name, if only one."""
    if project_id is None:
        rows = store.all("SELECT * FROM sections WHERE user_id = ? AND name = ? COLLATE NOCASE", user_id, name)
        if len(rows) == 1:
            return rows[0]
        raise ProjectError(f"Which project is the section {name!r} in? Name the project too." if rows
                           else f"No section called {name!r}. A section belongs to a project: name that too.")
    r = (store.one("SELECT * FROM sections WHERE project_id = ? AND name = ?", project_id, name)
         or store.one("SELECT * FROM sections WHERE project_id = ? AND name = ? COLLATE NOCASE ORDER BY id LIMIT 1",
                      project_id, name))
    if r or not create:
        return r
    cur = store.run("INSERT INTO sections (user_id, project_id, name, position, created) VALUES (?, ?, ?, ?, ?)",
                    user_id, project_id, name, _next(store, "sections", "project_id = ?", project_id), iso())
    return store.one("SELECT * FROM sections WHERE id = ?", cur.lastrowid)


def _visible(store: Store, viewer: dict, table: str, row_id: int):
    r = store.one(f"SELECT * FROM {table} WHERE id = ?", row_id)
    what = {"projects": "project", "sections": "section"}[table]
    if not r or not members.can_view(store, viewer, r["user_id"]):
        raise ProjectError(f"No {what} #{row_id}.", 404)
    return r


def _next(store: Store, table: str, where: str, *args) -> int:
    return store.one(f"SELECT COALESCE(MAX(position), 0) + 1 AS p FROM {table} WHERE {where}", *args)["p"]


def reorder(store: Store, table: str, where: str, args: list, item_id: int, index: int) -> None:
    """Put `item_id` at `index` (0 = first) among the rows matching `where`, numbering them 1..n."""
    ids = [r["id"] for r in store.all(f"SELECT id FROM {table} WHERE {where} ORDER BY position, id", *args)]
    if item_id in ids:
        ids.remove(item_id)
    ids.insert(max(0, min(int(index), len(ids))), item_id)
    for pos, i in enumerate(ids, 1):
        store.run(f"UPDATE {table} SET position = ? WHERE id = ? AND position != ?", pos, i, pos)


# --- projects -----------------------------------------------------------------------------------------

def _name(v) -> str:
    v = " ".join(str(v or "").split())[:100]
    if not v:
        raise ProjectError("A project needs a name.")
    return v


def _color(v) -> str:
    v = str(v or "").strip().lower()
    if v not in COLORS:
        raise ProjectError(f"color must be one of: {', '.join(c for c in COLORS if c)} (or empty).")
    return v


def _id(v, what: str) -> int | None:
    if v in (None, "", 0):
        return None
    if isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and v.isdigit())):
        raise ProjectError(f"{what} must be an id.")
    return int(v)


def _depth(store: Store, project_id: int | None) -> int:
    """How deep a project is (1: top level); 0 for none."""
    if project_id is None:
        return 0
    return store.one("""WITH RECURSIVE up(id, parent_id, n) AS (
        SELECT id, parent_id, 1 FROM projects WHERE id = ?
        UNION ALL SELECT p.id, p.parent_id, up.n + 1 FROM projects p JOIN up ON p.id = up.parent_id WHERE up.n < 20)
        SELECT MAX(n) AS n FROM up""", project_id)["n"] or 0


def _height(store: Store, project_id: int) -> int:
    return store.one("""WITH RECURSIVE down(id, n) AS (
        SELECT id, 1 FROM projects WHERE id = ?
        UNION ALL SELECT p.id, down.n + 1 FROM projects p JOIN down ON p.parent_id = down.id WHERE down.n < 20)
        SELECT MAX(n) AS n FROM down""", project_id)["n"]


def _check_parent(store: Store, user_id: int, project_id: int | None, parent_id: int | None) -> None:
    if parent_id is None:
        return
    owned(store, user_id, parent_id)
    if project_id is not None:
        up = [r["id"] for r in store.all("""WITH RECURSIVE up(id, parent_id) AS (
            SELECT id, parent_id FROM projects WHERE id = ?
            UNION ALL SELECT p.id, p.parent_id FROM projects p JOIN up ON p.id = up.parent_id) SELECT id FROM up""",
                                           parent_id)]
        if project_id in up:
            raise ProjectError("A project can't sit inside itself.")
    if _depth(store, parent_id) + (_height(store, project_id) if project_id else 1) > MAX_DEPTH:
        raise ProjectError(f"Projects nest at most {MAX_DEPTH} levels deep.")


def _insert(store: Store, user_id: int, name: str, parent_id: int | None, color: str, favorite: bool) -> int:
    return store.run("INSERT INTO projects (user_id, name, parent_id, color, favorite, position, created)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?)", user_id, name, parent_id, color, int(favorite),
                     _next(store, "projects", "user_id = ?", user_id), iso()).lastrowid


def _taken(store: Store, user_id: int, name: str, but: int | None = None) -> None:
    if store.one("SELECT 1 FROM projects WHERE user_id = ? AND name = ? COLLATE NOCASE AND id IS NOT ?",
                 user_id, name, but):
        raise ProjectError(f"There's already a project called {name}.", 409)


def list_projects(store: Store, user_id: int, archived: bool = False) -> list[dict]:
    """Favorites first, then in order. Sub-projects come in the same list with their `parentId`."""
    sql = "SELECT * FROM projects WHERE user_id = ?" + ("" if archived else " AND archived = 0")
    return [to_dict(r) for r in store.all(sql + " ORDER BY favorite DESC, position, id", user_id)]


def create(store: Store, user: dict, data: dict, member: int | None = None) -> dict:
    owner = members.target(store, user, member)
    name = _name(data.get("name"))
    parent = _id(data.get("parentId"), "parentId")
    with store.tx():
        _taken(store, owner, name)
        _check_parent(store, owner, None, parent)
        pid = _insert(store, owner, name, parent, _color(data.get("color")), bool(data.get("favorite")))
    return to_dict(store.one("SELECT * FROM projects WHERE id = ?", pid))


def update(store: Store, user: dict, project_id: int, data: dict) -> dict:
    with store.tx():
        r = _visible(store, user, "projects", project_id)
        owner = r["user_id"]
        cols: dict[str, Any] = {}
        if "name" in data:
            cols["name"] = _name(data["name"])
            _taken(store, owner, cols["name"], project_id)
        if "color" in data:
            cols["color"] = _color(data["color"])
        if "favorite" in data:
            cols["favorite"] = int(bool(data["favorite"]))
        if "parentId" in data:
            cols["parent_id"] = _id(data["parentId"], "parentId")
            _check_parent(store, owner, project_id, cols["parent_id"])
        if "layout" in data:
            from .filters import layout
            cols["layout"] = layout(data["layout"])
        if "archived" in data:
            cols["archived"] = int(bool(data["archived"]))
            if cols["archived"] and store.one(
                    "SELECT 1 FROM tasks WHERE project_id = ? AND status IN ('open', 'done') LIMIT 1", project_id):
                raise ProjectError("Finish or move the open tasks in this project before archiving it.", 409)
        if cols:
            store.run(f"UPDATE projects SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?",
                      *cols.values(), project_id)
        if "name" in cols:  # tasks keep the name too, for older readers
            store.run("UPDATE tasks SET project = ? WHERE project_id = ?", cols["name"], project_id)
        if data.get("position") is not None:
            parent = cols.get("parent_id", r["parent_id"])
            reorder(store, "projects", "user_id = ? AND parent_id IS ?", [owner, parent], project_id, data["position"])
    return to_dict(store.one("SELECT * FROM projects WHERE id = ?", project_id))


def delete(store: Store, user: dict, project_id: int) -> dict:
    """Its tasks are left with no project, its sub-projects move up a level, its sections go."""
    with store.tx():
        r = _visible(store, user, "projects", project_id)
        from . import sharing
        sharing.on_delete(store, project_id)
        moved = store.run("UPDATE tasks SET project_id = NULL, project = '', section_id = NULL WHERE project_id = ?",
                          project_id).rowcount
        store.run("UPDATE projects SET parent_id = ? WHERE parent_id = ?", r["parent_id"], project_id)
        store.run("DELETE FROM sections WHERE project_id = ?", project_id)
        store.run("DELETE FROM projects WHERE id = ?", project_id)
    return {"ok": True, "id": project_id, "tasks": moved}


# --- sections -----------------------------------------------------------------------------------------

def list_sections(store: Store, user_id: int, project_id: int | None = None) -> list[dict]:
    if project_id is not None:
        rows = store.all("SELECT * FROM sections WHERE user_id = ? AND project_id = ? ORDER BY position, id",
                         user_id, project_id)
    else:
        rows = store.all("SELECT * FROM sections WHERE user_id = ? ORDER BY project_id, position, id", user_id)
    return [section_dict(r) for r in rows]


def create_section(store: Store, user: dict, data: dict) -> dict:
    pid = _id(data.get("projectId"), "projectId")
    if pid is None:
        raise ProjectError("A section belongs to a project: give projectId.")
    name = _name(data.get("name"))
    with store.tx():
        p = _visible(store, user, "projects", pid)
        if section_by_name(store, p["user_id"], pid, name, create=False):
            raise ProjectError(f"{p['name']} already has a section called {name}.", 409)
        s = section_by_name(store, p["user_id"], pid, name)
    return section_dict(s)


def update_section(store: Store, user: dict, section_id: int, data: dict) -> dict:
    with store.tx():
        s = _visible(store, user, "sections", section_id)
        if "name" in data:
            name = _name(data["name"])
            if store.one("SELECT 1 FROM sections WHERE project_id = ? AND name = ? COLLATE NOCASE AND id != ?",
                         s["project_id"], name, section_id):
                raise ProjectError(f"This project already has a section called {name}.", 409)
            store.run("UPDATE sections SET name = ? WHERE id = ?", name, section_id)
        if data.get("position") is not None:
            reorder(store, "sections", "project_id = ?", [s["project_id"]], section_id, data["position"])
    return section_dict(store.one("SELECT * FROM sections WHERE id = ?", section_id))


def delete_section(store: Store, user: dict, section_id: int) -> dict:
    """Its tasks stay in the project, outside any section."""
    with store.tx():
        _visible(store, user, "sections", section_id)
        store.run("UPDATE tasks SET section_id = NULL WHERE section_id = ?", section_id)
        store.run("DELETE FROM sections WHERE id = ?", section_id)
    return {"ok": True, "id": section_id}


# --- routes -------------------------------------------------------------------------------------------

def structure(store: Store, uid: int) -> dict:
    """What the web app draws its lists from: projects (archived and joined ones too), sections, labels, filters."""
    from . import filters, labels, sharing
    ps = sharing.annotate(store, uid, list_projects(store, uid, archived=True) + sharing.joined(store, uid))
    return {"projects": ps, "sections": list_sections(store, uid) + sharing.sections_of_joined(store, uid),
            "labels": labels.list_labels(store, uid), "filters": filters.list_filters(store, uid)}


def router(store: Store, current_user: Callable) -> APIRouter:
    from . import edits, filters, labels, tasks  # tasks.py imports this module

    r = APIRouter()

    def target(user: dict, member: int | None) -> int:
        return members.target(store, user, member)

    @r.get("/api/structure")
    def get_structure(request: Request, member: int | None = None, user: dict = Depends(current_user)):
        """Projects (archived too), sections and labels in one call: what the web app draws its lists from."""
        uid = target(user, member)
        return answer(request, store, uid, lambda: structure(store, uid))

    @r.get("/api/projects")
    def get_projects(archived: bool = False, member: int | None = None, user: dict = Depends(current_user)):
        return list_projects(store, target(user, member), archived)

    @r.post("/api/projects")
    def post_project(data: dict[str, Any] = Body(...), member: int | None = None, user: dict = Depends(current_user)):
        return create(store, user, data, member)

    @r.patch("/api/projects/{project_id}")
    def patch_project(project_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return update(store, user, project_id, data)

    @r.delete("/api/projects/{project_id}")
    def delete_project(project_id: int, user: dict = Depends(current_user)):
        return delete(store, user, project_id)

    @r.get("/api/sections")
    def get_sections(projectId: int | None = None, member: int | None = None, user: dict = Depends(current_user)):
        return list_sections(store, target(user, member), projectId)

    @r.post("/api/sections")
    def post_section(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return create_section(store, user, data)

    @r.patch("/api/sections/{section_id}")
    def patch_section(section_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return update_section(store, user, section_id, data)

    @r.delete("/api/sections/{section_id}")
    def delete_section_(section_id: int, user: dict = Depends(current_user)):
        return delete_section(store, user, section_id)

    @r.post("/api/tasks/{task_id}/move")
    def move_task(task_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """Move a task: any of projectId (null: no project), sectionId, parentId, and `index`, its place among
        its siblings (0 = first). Sub-tasks move with it."""
        place = {k: data[k] for k in tasks.PLACEMENT if k in data}
        with store.tx():
            if place:
                edits.edit(store, user, task_id, place)
            else:
                tasks.visible(store, user, task_id)
            if data.get("index") is not None:
                tasks.reorder(store, task_id, data["index"])
        return tasks.get(store, task_id)

    return r


def label_color(v) -> str:
    """The same palette for labels."""
    return _color(v)

