"""The bounty board: a task posted for anyone allowed to take it. The first to claim it gets it on their own list.

    open --(someone claims it)--> claimed   (a normal open task now exists on the claimer's list)
         --(the poster withdraws)-> withdrawn

Who sees a post, and may claim it:
    a post in a shared project      the project's members (sharing.py): the project's "up for grabs" tasks
    any other post                  the members who let the poster offer them tasks: those who added the poster as a
                                    contact, or chose them as partner (members.may_offer)
The poster sees their own posts and may claim one themselves (taking it back for themselves). Claiming is like
accepting an offer: the claimer may change the points, the penalty or the due time, and a post never touches anyone's
list or ledger until it's claimed. The task pays into the claimer's wallet; the poster is its giver (`created_by`), so
they hear when it's finished (tasks.complete), and if it's missed, the claimer's partner hears, as for any task.
"""

import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Body, Depends

from . import members, notify, sharing, tasks
from .db import Store, iso, points
from .tasks import TaskError

FIELDS = ("title", "notes", "points", "penalty", "tags", "due", "projectId")
SELECT = ("SELECT p.*, pr.name AS project, c.name AS claimer FROM posts p LEFT JOIN projects pr ON pr.id = p.project_id"
          " LEFT JOIN users c ON c.id = p.claimed_by")


def to_dict(r) -> dict:
    return {"id": r["id"], "from": r["from_name"], "fromUserId": r["user_id"], "projectId": r["project_id"],
            "project": r["project"] or "", "title": r["title"], "notes": r["notes"], "points": points(r["points"]),
            "penalty": points(r["penalty"]), "tags": json.loads(r["tags"]), "due": r["due"], "status": r["status"],
            "claimedBy": r["claimed_by"], "claimer": r["claimer"], "taskId": r["task_id"], "created": r["created"],
            "decidedAt": r["decided_at"]}


def may_see(store: Store, user_id: int, r) -> bool:
    if r["user_id"] == user_id:
        return True
    if r["project_id"] is not None:
        return sharing.is_member(store, user_id, r["project_id"])
    return members.may_offer(store, r["user_id"], user_id)


def _visible(store: Store, user: dict, post_id: int):
    r = store.one(SELECT + " WHERE p.id = ?", post_id)
    if not r or not may_see(store, user["id"], r):
        raise TaskError(f"No post #{post_id}.", 404)
    return r


def audience(store: Store, poster: int, project_id: int | None) -> list[int]:
    """Who sees a new post (besides the poster)."""
    if project_id is not None:
        return [p["id"] for p in sharing.people(store, project_id) if p["id"] != poster]
    ids = {r["user_id"] for r in store.all("SELECT user_id FROM contacts WHERE contact_id = ?", poster)}
    ids |= set(members.partnered_ids(store, poster))
    return sorted(ids - {poster})


def create(store: Store, user: dict, data: dict) -> dict:
    idem = str(data.get("idem_key") or "")[:100] or None
    data = {k: v for k, v in data.items() if k != "idem_key"}
    unknown = set(data) - set(FIELDS)
    if unknown:
        raise TaskError(f"Can't post {', '.join(sorted(unknown))}. A post has {', '.join(FIELDS)}.")
    d = tasks._clean(data, partial=False)
    pid = d.get("project_id")
    if pid is not None:
        if not sharing.is_member(store, user["id"], pid):
            raise TaskError(f"No project #{pid}.", 404)
    with store.tx():
        if idem:
            seen = store.one(SELECT + " WHERE p.idem_key = ?", idem)
            if seen:
                if seen["user_id"] != user["id"]:
                    raise TaskError("That idem_key was already used for another post.", 409)
                return to_dict(seen)
        cur = store.run("INSERT INTO posts (user_id, from_name, project_id, title, notes, points, penalty, tags, due,"
                        " idem_key, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        user["id"], user["name"], pid, d["title"], d.get("notes", ""), d["points"],
                        d.get("penalty") or 0, d.get("tags", "[]"), d.get("due"), idem, iso())
    post = to_dict(store.one(SELECT + " WHERE p.id = ?", cur.lastrowid))
    where = f" in {post['project']}" if pid is not None else ""
    for uid in audience(store, user["id"], pid):
        notify.send(store, uid, f"Up for grabs{where}: {post['title']}",
                    f"{post['points']:g} points from {user['name']}. First to claim it gets it.", "/#board")
    return post


def list_posts(store: Store, user: dict, project_id: int | None = None) -> dict:
    """{open: posts you may claim (not yours), mine: your own posts, newest first}."""
    uid = user["id"]
    if project_id is not None:
        if not sharing.is_member(store, uid, project_id):
            raise TaskError(f"No project #{project_id}.", 404)
        rows = store.all(SELECT + " WHERE p.project_id = ? AND p.status = 'open' ORDER BY p.due IS NULL, p.due, p.id",
                         project_id)
    else:
        rows = store.all(SELECT + " WHERE p.status = 'open' AND p.user_id != ? AND ("
                         " (p.project_id IS NULL AND (p.user_id IN (SELECT contact_id FROM contacts WHERE user_id = ?)"
                         "   OR p.user_id = (SELECT partner_id FROM partners WHERE user_id = ? AND accepted IS NOT NULL)))"
                         " OR p.project_id IN (SELECT id FROM projects WHERE user_id = ?"
                         "   UNION SELECT project_id FROM project_members WHERE user_id = ?))"
                         " ORDER BY p.due IS NULL, p.due, p.id", uid, uid, uid, uid, uid)
    own = store.all(SELECT + " WHERE p.user_id = ? ORDER BY p.status != 'open', p.id DESC LIMIT 50", uid)
    return {"open": [to_dict(r) for r in rows if r["user_id"] != uid or project_id is not None],
            "mine": [to_dict(r) for r in own]}


def open_count(store: Store, user_id: int) -> int:
    """Posts this member could claim (not their own)."""
    return len(list_posts(store, {"id": user_id})["open"])


def claim(store: Store, user: dict, post_id: int, changes: dict | None = None) -> dict:
    changes = changes or {}
    if set(changes) - {"points", "penalty", "due"}:
        raise TaskError("When claiming you can only change the points, the penalty or the due time.")
    with store.tx():
        r = _visible(store, user, post_id)
        if r["status"] != "open":
            raise TaskError(f"Too late: this was already {r['status']}" + (f" by {r['claimer']}." if r["claimer"] else "."),
                            409)
        d = {"title": r["title"], "notes": r["notes"], "points": points(r["points"]), "tags": json.loads(r["tags"]),
             "due": r["due"], **changes}
        d = tasks._clean(d, partial=False)
        if r["project_id"] is not None and sharing.is_member(store, user["id"], r["project_id"]):
            d["project_id"] = r["project_id"]
        penalty = d["penalty"] if d.get("penalty") is not None else r["penalty"]
        mine = r["user_id"] == user["id"]
        task_id = tasks.insert(store, user["id"], d, penalty, r["user_id"], offered_by=None if mine else r["from_name"])
        if not store.run("UPDATE posts SET status = 'claimed', claimed_by = ?, task_id = ?, decided_at = ?"
                         " WHERE id = ? AND status = 'open'", user["id"], task_id, iso(), post_id).rowcount:
            raise TaskError("Too late: someone else just claimed it.", 409)
    if not mine:
        notify.send(store, r["user_id"], f"{user['name']} claimed: {r['title']}", "It's on their list now.", "/#board")
    return {"post": to_dict(store.one(SELECT + " WHERE p.id = ?", post_id)), "task": tasks.get(store, task_id)}


def withdraw(store: Store, user: dict, post_id: int) -> dict:
    with store.tx():
        r = _visible(store, user, post_id)
        if r["user_id"] != user["id"]:
            raise TaskError("Only the member who posted it can withdraw it.", 403)
        if r["status"] != "open":
            raise TaskError(f"This post was already {r['status']}.", 409)
        store.run("UPDATE posts SET status = 'withdrawn', decided_at = ? WHERE id = ?", iso(), post_id)
    return to_dict(store.one(SELECT + " WHERE p.id = ?", post_id))


# --- routes ------------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/board")
    def get_board(projectId: int | None = None, user: dict = Depends(current_user)):
        """`open`: posts you may claim (from members you let offer you tasks, and from your shared projects); `mine`:
        what you posted. With `projectId`, that shared project's open posts (yours too)."""
        return list_posts(store, user, projectId)

    @rt.post("/api/board")
    def post_board(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """Post a task for anyone allowed to claim it (`projectId`: only that shared project's members)."""
        return create(store, user, data)

    @rt.post("/api/board/{post_id}/claim")
    def post_claim(post_id: int, data: dict[str, Any] = Body(default={}), user: dict = Depends(current_user)):
        """Claim a post: it becomes a task on your list. You may change points, penalty or due."""
        return claim(store, user, post_id, data)

    @rt.post("/api/board/{post_id}/withdraw")
    def post_withdraw(post_id: int, user: dict = Depends(current_user)):
        return withdraw(store, user, post_id)

    return rt
