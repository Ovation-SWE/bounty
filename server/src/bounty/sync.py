"""GET /api/sync: everything the web app keeps in memory, in one call, and after the first time only what changed.

    since      the `token` of the last answer. Without one (or with one from before the server restarted) the answer is
               whole: `reset` is true and `tasks` holds every open or unreviewed task.
    structure  the `structureTag` of the last answer; `structure` and `facets` come only when it no longer matches.

    -> {token, user (whose), reset, tasks: [changed, still active], gone: [ids no longer active, or deleted], structureTag,
        structure?, facets?, summary}

`task_log` holds, per task, the number of its last change (one row a task, so it never outgrows the tasks). Triggers
write it, so no code path can forget to: any change to the task itself, and to what else its JSON shows (an offer or
a board post giving it away, the name of whoever it was offered to). A task's `overdue` also changes with the clock
alone; clients work that out from `due` themselves.
"""

import hashlib
import json
from collections.abc import Callable

from fastapi import APIRouter, Depends, Request

from . import projects, summary, tasks
from .db import BOOT, Store
from .web import answer


def _token(store: Store, user_id: int) -> str:
    seq = store.one("SELECT COALESCE(MAX(seq), 0) AS n FROM task_log WHERE user_id = ?", user_id)["n"]
    return f"{BOOT}.{seq}"


def _since(token: str | None) -> int | None:
    """The change number in a token of this server process, else None."""
    boot, _, seq = (token or "").partition(".")
    return int(seq) if boot == BOOT and seq.isdigit() else None


def sync(store: Store, user: dict, since: str | None = None, structure: str | None = None) -> dict:
    uid = user["id"]
    with store.lock:  # one moment for all of it: no write lands between the tasks and the token
        head = summary.summary(store, user)
        token, at = _token(store, uid), _since(since)
        if at is not None and at > int(token.partition(".")[2]):
            at = None
        if at is None:
            rows, gone = tasks.list_tasks(store, uid, "active", limit=None), []
        else:
            rows, gone = tasks.changed_since(store, uid, at)
        whole = {"structure": projects.structure(store, uid), "facets": tasks.facets(store, uid)}
    tag = hashlib.blake2b(json.dumps(whole).encode(), digest_size=8).hexdigest()
    return {"token": token, "user": uid, "reset": at is None, "tasks": rows, "gone": gone, "structureTag": tag,
            **({} if structure == tag else whole), "summary": head}


def router(store: Store, current_user: Callable) -> APIRouter:
    r = APIRouter()

    @r.get("/api/sync")
    def get_sync(request: Request, since: str | None = None, structure: str | None = None,
                 user: dict = Depends(current_user)):
        """Your open tasks, projects, labels, filters and summary; with `since`, only the tasks that changed."""
        return answer(request, store, user["id"], lambda: sync(store, user, since, structure))

    return r
