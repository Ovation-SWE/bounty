"""Temptation bundles (pressure and recovery, P6): "while I work on this task, <app item> is free".

    GET    /api/tasks/{id}/bundles          a task's bundles (its member, or their reviewer)
    POST   /api/tasks/{id}/bundles {appId, item}
    DELETE /api/bundles/{id}

A bundle ties one of the member's paired apps (and an item it names, or '' for anything in it) to a task. While a
work session on that task runs, GET /api/v1/allowance lists `bundles: [{item, session, until}]` for that app, and
usage reported with that `session` doesn't count toward the allowance (`usage.free`). Ending the session ends the
window. Nothing here touches the ledger, and an app that ignores `bundles` still works.
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends

from . import members, tasks, work
from .db import Store, iso, now as utcnow, parse_time
from .tasks import TaskError


def _d(r) -> dict:
    return {"id": r["id"], "taskId": r["task_id"], "app": {"id": r["app_id"], "name": r["app_name"]},
            "item": r["item"], "created": r["created"]}


_SQL = "SELECT b.*, a.name AS app_name FROM bundles b JOIN apps a ON a.id = b.app_id"


def list_for(store: Store, user: dict, task_id: int) -> list[dict]:
    tasks.visible(store, user, task_id)
    return [_d(r) for r in store.all(_SQL + " WHERE b.task_id = ? ORDER BY b.id", task_id)]


def add(store: Store, user: dict, task_id: int, app_id: int, item: str = "") -> dict:
    r = tasks.visible(store, user, task_id)
    if r["user_id"] != user["id"]:
        raise TaskError("Only the member whose task it is bundles it.", 403)
    if not store.one("SELECT 1 FROM apps WHERE id = ? AND user_id = ? AND revoked = 0", app_id, user["id"]):
        raise TaskError("Pick one of your paired apps.", 404)
    item = str(item or "").strip()[:200]
    if store.one("SELECT 1 FROM bundles WHERE task_id = ? AND app_id = ? AND item = ?", task_id, app_id, item):
        raise TaskError("That bundle is already there.", 409)
    if store.one("SELECT COUNT(*) AS n FROM bundles WHERE task_id = ?", task_id)["n"] >= 10:
        raise TaskError("A task can have up to 10 bundles.")
    cur = store.run("INSERT INTO bundles (user_id, task_id, app_id, item, created) VALUES (?, ?, ?, ?, ?)",
                    user["id"], task_id, app_id, item, iso())
    return _d(store.one(_SQL + " WHERE b.id = ?", cur.lastrowid))


def remove(store: Store, user: dict, bundle_id: int) -> dict:
    if not store.run("DELETE FROM bundles WHERE id = ? AND user_id = ?", bundle_id, user["id"]).rowcount:
        raise TaskError(f"No bundle #{bundle_id}.", 404)
    return {"deleted": bundle_id}


def session_key(session_id: int) -> str:
    return f"w{session_id}"


def _until(w) -> datetime:
    return parse_time(w["started"]) + timedelta(minutes=w["planned_min"] + work.OVERRUN)


def open_now(store: Store, uid: int, app_id: int, when: datetime | None = None) -> list[dict]:
    """Free windows open now for this app: the running work session's task's bundles."""
    t = when or utcnow()
    w = store.one("SELECT * FROM work_sessions WHERE user_id = ? AND ended IS NULL", uid)
    if not w or not w["task_id"] or t > _until(w):
        return []
    return [{"item": r["item"], "session": session_key(w["id"]), "until": iso(_until(w))} for r in store.all(
        "SELECT item FROM bundles WHERE task_id = ? AND app_id = ? ORDER BY id", w["task_id"], app_id)]


def is_free(store: Store, uid: int, app_id: int | None, item: str, session: str | None, at: datetime) -> bool:
    """Usage reported with a bundle's session, for its app and item, while that session ran."""
    if not session or app_id is None or not session.startswith("w") or not session[1:].isdigit():
        return False
    w = store.one("SELECT * FROM work_sessions WHERE id = ? AND user_id = ?", int(session[1:]), uid)
    if not w or not w["task_id"]:
        return False
    end = min(parse_time(w["ended"]), _until(w)) if w["ended"] else _until(w)
    if not parse_time(w["started"]) <= at <= end:
        return False
    return store.one("SELECT 1 FROM bundles WHERE task_id = ? AND app_id = ? AND (item = '' OR item = ?)",
                     w["task_id"], app_id, item) is not None


def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/tasks/{task_id}/bundles")
    def get_bundles(task_id: int, user: dict = Depends(current_user)):
        return list_for(store, user, task_id)

    @rt.post("/api/tasks/{task_id}/bundles")
    def post_bundle(task_id: int, appId: int = Body(..., embed=True), item: str = Body("", embed=True),  # noqa: N803
                    user: dict = Depends(current_user)):
        """While a work session on this task runs, the app's item ('' for anything in it) is free."""
        return add(store, user, task_id, appId, item)

    @rt.delete("/api/bundles/{bundle_id}")
    def delete_bundle(bundle_id: int, user: dict = Depends(current_user)):
        return remove(store, user, bundle_id)

    return rt
