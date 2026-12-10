"""Labels: each member's own, any number per task (`task_labels`). They were called tags, and still are in the
API's `tags` field and the `tag` filter: `tasks.tags` keeps the task's label names, kept in step from here.

A label named in a task edit or a quick-add line (#name) is made if the member doesn't have it yet.
Renaming a label renames it on every task; deleting it takes it off every task.
"""

import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import members, projects
from .db import Store, iso
from .projects import ProjectError


def to_dict(r) -> dict:
    return {"id": r["id"], "name": r["name"], "color": r["color"], "favorite": bool(r["favorite"]),
            "position": r["position"], "userId": r["user_id"]}


def clean_name(v) -> str:
    return str(v or "").strip().lstrip("#@")[:50]


def list_labels(store: Store, user_id: int) -> list[dict]:
    return [to_dict(r) for r in store.all("SELECT * FROM labels WHERE user_id = ? ORDER BY favorite DESC, position, id",
                                          user_id)]


def by_name(store: Store, user_id: int, name: str, create: bool = True):
    r = (store.one("SELECT * FROM labels WHERE user_id = ? AND name = ?", user_id, name)
         or store.one("SELECT * FROM labels WHERE user_id = ? AND name = ? COLLATE NOCASE ORDER BY id LIMIT 1",
                      user_id, name))
    if r or not create:
        return r
    pos = store.one("SELECT COALESCE(MAX(position), 0) + 1 AS p FROM labels WHERE user_id = ?", user_id)["p"]
    cur = store.run("INSERT INTO labels (user_id, name, position, created) VALUES (?, ?, ?, ?)", user_id, name, pos, iso())
    return store.one("SELECT * FROM labels WHERE id = ?", cur.lastrowid)


def set_for_task(store: Store, task_id: int, user_id: int, names: list[str]) -> None:
    """Give a task exactly these labels (the member's own, made if missing) and keep `tasks.tags` in step."""
    ids = {}
    for n in names:
        n = clean_name(n)
        if n:
            r = by_name(store, user_id, n)
            ids[r["id"]] = r["name"]
    store.run("DELETE FROM task_labels WHERE task_id = ?", task_id)
    for i in ids:
        store.run("INSERT INTO task_labels (task_id, label_id) VALUES (?, ?)", task_id, i)
    store.run("UPDATE tasks SET tags = ? WHERE id = ?", json.dumps(sorted(set(ids.values()))), task_id)


def copy(store: Store, from_task: int, to_task: int) -> None:
    store.run("INSERT OR IGNORE INTO task_labels (task_id, label_id) SELECT ?, label_id FROM task_labels WHERE task_id = ?",
              to_task, from_task)


def _resync(store: Store, task_ids: list[int]) -> None:
    for t in task_ids:
        names = [r["name"] for r in store.all("SELECT l.name FROM task_labels tl JOIN labels l ON l.id = tl.label_id"
                                              " WHERE tl.task_id = ? ORDER BY l.name", t)]
        store.run("UPDATE tasks SET tags = ? WHERE id = ?", json.dumps(names), t)


def _visible(store: Store, viewer: dict, label_id: int):
    r = store.one("SELECT * FROM labels WHERE id = ?", label_id)
    if not r or not members.can_view(store, viewer, r["user_id"]):
        raise ProjectError(f"No label #{label_id}.", 404)
    return r


def _name(v) -> str:
    n = clean_name(v)
    if not n or any(c.isspace() for c in n):
        raise ProjectError("A label needs a name, with no spaces.")
    return n


def create(store: Store, user: dict, data: dict, member: int | None = None) -> dict:
    owner = members.target(store, user, member)
    name = _name(data.get("name"))
    with store.tx():
        if by_name(store, owner, name, create=False):
            raise ProjectError(f"There's already a label called {name}.", 409)
        r = by_name(store, owner, name)
        store.run("UPDATE labels SET color = ?, favorite = ? WHERE id = ?", projects.label_color(data.get("color")),
                  int(bool(data.get("favorite"))), r["id"])
    return to_dict(store.one("SELECT * FROM labels WHERE id = ?", r["id"]))


def update(store: Store, user: dict, label_id: int, data: dict) -> dict:
    with store.tx():
        r = _visible(store, user, label_id)
        cols: dict[str, Any] = {}
        if "name" in data:
            cols["name"] = _name(data["name"])
            if store.one("SELECT 1 FROM labels WHERE user_id = ? AND name = ? COLLATE NOCASE AND id != ?",
                         r["user_id"], cols["name"], label_id):
                raise ProjectError(f"There's already a label called {cols['name']}.", 409)
        if "color" in data:
            cols["color"] = projects.label_color(data["color"])
        if "favorite" in data:
            cols["favorite"] = int(bool(data["favorite"]))
        if cols:
            store.run(f"UPDATE labels SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", *cols.values(), label_id)
        if "name" in cols:
            _resync(store, [x["task_id"] for x in store.all("SELECT task_id FROM task_labels WHERE label_id = ?", label_id)])
        if data.get("position") is not None:
            projects.reorder(store, "labels", "user_id = ?", [r["user_id"]], label_id, data["position"])
    return to_dict(store.one("SELECT * FROM labels WHERE id = ?", label_id))


def delete(store: Store, user: dict, label_id: int) -> dict:
    with store.tx():
        _visible(store, user, label_id)
        ids = [x["task_id"] for x in store.all("SELECT task_id FROM task_labels WHERE label_id = ?", label_id)]
        store.run("DELETE FROM task_labels WHERE label_id = ?", label_id)
        store.run("DELETE FROM labels WHERE id = ?", label_id)
        _resync(store, ids)
    return {"ok": True, "id": label_id, "tasks": len(ids)}


def router(store: Store, current_user: Callable) -> APIRouter:
    r = APIRouter()

    @r.get("/api/labels")
    def get_labels(member: int | None = None, user: dict = Depends(current_user)):
        return list_labels(store, members.target(store, user, member))

    @r.post("/api/labels")
    def post_label(data: dict[str, Any] = Body(...), member: int | None = None, user: dict = Depends(current_user)):
        return create(store, user, data, member)

    @r.patch("/api/labels/{label_id}")
    def patch_label(label_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return update(store, user, label_id, data)

    @r.delete("/api/labels/{label_id}")
    def delete_label(label_id: int, user: dict = Depends(current_user)):
        return delete(store, user, label_id)

    return r
