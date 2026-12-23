"""The bounty board: a task posted for anyone allowed to take it. The first to claim it gets it on their own list.

    open --(someone claims it)--> claimed   (a normal open task now exists on the claimer's list)
         --(the poster withdraws)-> withdrawn

Who sees a post, and may claim it:
    a post in a shared project      the project's members (sharing.py): the project's "up for grabs" tasks
    any other post                  the members who let the poster offer them tasks: those who added the poster as a
                                    contact, or chose them as partner (members.may_offer)
A post may be for more than one claim: `slots` claims in all (default 1; 0: no limit), and `perPerson` claims by one
member (default 1; 0: no limit), e.g. "wash a car, 10 points each, five cars" or "tidy the kitchen, as often as you
like". Someone claiming again must have finished (or dropped) their last one first, so nobody hoards the slots. The
post stays open until its slots are taken; each claim is its own task (`post_claims`).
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

FIELDS = ("title", "notes", "points", "penalty", "tags", "due", "projectId", "slots", "perPerson")
MAX_SLOTS = 1000
SELECT = ("SELECT p.*, pr.name AS project, c.name AS claimer,"
          " (SELECT COUNT(*) FROM post_claims pc WHERE pc.post_id = p.id) AS claim_count,"
          " (SELECT json_group_array(DISTINCT u.name) FROM post_claims pc JOIN users u ON u.id = pc.user_id"
          "  WHERE pc.post_id = p.id) AS claimer_names"
          " FROM posts p LEFT JOIN projects pr ON pr.id = p.project_id LEFT JOIN users c ON c.id = p.claimed_by")


def to_dict(r) -> dict:
    return {"id": r["id"], "from": r["from_name"], "fromUserId": r["user_id"], "projectId": r["project_id"],
            "project": r["project"] or "", "title": r["title"], "notes": r["notes"], "points": points(r["points"]),
            "penalty": points(r["penalty"]), "tags": json.loads(r["tags"]), "due": r["due"], "status": r["status"],
            "claimedBy": r["claimed_by"], "claimer": r["claimer"], "taskId": r["task_id"], "created": r["created"],
            "decidedAt": r["decided_at"], "sourceTaskId": r["source_task_id"], "slots": r["slots"],
            "perPerson": r["per_person"], "claimCount": r["claim_count"],
            "claimers": json.loads(r["claimer_names"] or "[]")}


def why_not(store: Store, user_id: int, r) -> str | None:
    """Why `user_id` can't claim the post now, or None if they can."""
    if r["status"] != "open":
        return f"Too late: this was already {r['status']}" + (f" by {r['claimer']}." if r["claimer"] else ".")
    if r["slots"] and r["claim_count"] >= r["slots"]:
        return "Too late: every claim is taken."
    mine = store.one("SELECT COUNT(*) AS n, SUM(t.status = 'open') AS open FROM post_claims pc"
                     " LEFT JOIN tasks t ON t.id = pc.task_id WHERE pc.post_id = ? AND pc.user_id = ?", r["id"], user_id)
    if r["per_person"] and mine["n"] >= r["per_person"]:
        return "You've claimed this as many times as it allows." if r["per_person"] > 1 else "You already claimed this."
    if mine["open"]:
        return "Finish the one you claimed first, then claim it again."
    return None


def for_viewer(store: Store, user_id: int, r) -> dict:
    """A post as `user_id` sees it: plus `canClaim`, `myClaims` and, if they can't, `why`."""
    d = to_dict(r)
    d["myClaims"] = store.one("SELECT COUNT(*) AS n FROM post_claims WHERE post_id = ? AND user_id = ?",
                              r["id"], user_id)["n"]
    why = why_not(store, user_id, r)
    d["canClaim"] = why is None
    if why:
        d["why"] = why
    return d


def _count(v, what: str) -> int:
    """`slots` / `perPerson`: a whole number from 0 (no limit) to MAX_SLOTS."""
    if v in (None, ""):
        return 1
    if isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and v.isdigit())) \
            or not 0 <= int(v) <= MAX_SLOTS:
        raise TaskError(f"{what} must be a whole number from 0 (no limit) to {MAX_SLOTS}.")
    return int(v)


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


def create(store: Store, user: dict, data: dict, source_task_id: int | None = None) -> dict:
    """`source_task_id`: the poster's own task this post gives away (give.py); it leaves their list once claimed."""
    idem = str(data.get("idem_key") or "")[:100] or None
    data = {k: v for k, v in data.items() if k != "idem_key"}
    unknown = set(data) - set(FIELDS)
    if unknown:
        raise TaskError(f"Can't post {', '.join(sorted(unknown))}. A post has {', '.join(FIELDS)}.")
    slots, per = _count(data.pop("slots", None), "slots"), _count(data.pop("perPerson", None), "perPerson")
    if slots and per and per > slots:
        per = slots
    if source_task_id is not None and (slots, per) != (1, 1):
        raise TaskError("A task you give can be claimed once. Post a new one for more.")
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
                        " idem_key, created, source_task_id, slots, per_person) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                        " ?, ?)", user["id"], user["name"], pid, d["title"], d.get("notes", ""), d["points"],
                        d.get("penalty") or 0, d.get("tags", "[]"), d.get("due"), idem, iso(), source_task_id, slots, per)
    post = to_dict(store.one(SELECT + " WHERE p.id = ?", cur.lastrowid))
    where = f" in {post['project']}" if pid is not None else ""
    how = ("First to claim it gets it." if slots == 1 else f"{slots} people can claim it." if slots and per == 1
           else f"It can be claimed {slots} times." if slots else "Claim it as often as you like." if not per
           else "Everyone can claim it.")
    for uid in audience(store, user["id"], pid):
        notify.send(store, uid, f"Up for grabs{where}: {post['title']}",
                    f"{post['points']:g} points from {user['name']}. {how}", "/#board")
    return post


def _open_for(store: Store, uid: int) -> list:
    """Open posts from other members that `uid` may see."""
    return store.all(SELECT + " WHERE p.status = 'open' AND p.user_id != ? AND ("
                     " (p.project_id IS NULL AND (p.user_id IN (SELECT contact_id FROM contacts WHERE user_id = ?)"
                     "   OR p.user_id = (SELECT partner_id FROM partners WHERE user_id = ? AND accepted IS NOT NULL)))"
                     " OR p.project_id IN (SELECT id FROM projects WHERE user_id = ?"
                     "   UNION SELECT project_id FROM project_members WHERE user_id = ?))"
                     " ORDER BY p.due IS NULL, p.due, p.id", uid, uid, uid, uid, uid)


def list_posts(store: Store, user: dict, project_id: int | None = None) -> dict:
    """{open: posts you may claim (not yours), mine: your own posts, newest first}."""
    uid = user["id"]
    if project_id is not None:
        if not sharing.is_member(store, uid, project_id):
            raise TaskError(f"No project #{project_id}.", 404)
        rows = store.all(SELECT + " WHERE p.project_id = ? AND p.status = 'open' ORDER BY p.due IS NULL, p.due, p.id",
                         project_id)
    else:
        rows = _open_for(store, uid)
    own = store.all(SELECT + " WHERE p.user_id = ? ORDER BY p.status != 'open', p.id DESC LIMIT 50", uid)
    return {"open": [for_viewer(store, uid, r) for r in rows if r["user_id"] != uid or project_id is not None],
            "mine": [for_viewer(store, uid, r) for r in own]}


def open_count(store: Store, user_id: int) -> int:
    """Posts this member could claim now (not their own)."""
    return sum(why_not(store, user_id, r) is None for r in _open_for(store, user_id))


def claim(store: Store, user: dict, post_id: int, changes: dict | None = None) -> dict:
    changes = changes or {}
    if set(changes) - {"points", "penalty", "due"}:
        raise TaskError("When claiming you can only change the points, the penalty or the due time.")
    from . import give
    with store.tx():
        r = _visible(store, user, post_id)
        gone = r["status"] == "open" and give.stale(store, r["source_task_id"])
        if gone:  # the poster did it or dropped it themselves: the post comes down
            store.run("UPDATE posts SET status = 'withdrawn', decided_at = ? WHERE id = ?", iso(), post_id)
    if gone:
        raise TaskError(f"{r['from_name']} took this back: they did it or dropped it themselves.", 409)
    with store.tx():
        r = _visible(store, user, post_id)
        if (why := why_not(store, user["id"], r)) is not None:
            raise TaskError(why, 409)
        d = {"title": r["title"], "notes": r["notes"], "points": points(r["points"]), "tags": json.loads(r["tags"]),
             "due": r["due"], **changes}
        d = tasks._clean(d, partial=False)
        if r["project_id"] is not None and sharing.is_member(store, user["id"], r["project_id"]):
            d["project_id"] = r["project_id"]
        penalty = d["penalty"] if d.get("penalty") is not None else r["penalty"]
        mine = r["user_id"] == user["id"]
        if mine and r["source_task_id"] is not None:  # taking back a task you gave: it's still on your list
            store.run("UPDATE posts SET status = 'withdrawn', decided_at = ? WHERE id = ?", iso(), post_id)
            return {"post": to_dict(store.one(SELECT + " WHERE p.id = ?", post_id)),
                    "task": tasks.get(store, r["source_task_id"])}
        task_id = tasks.insert(store, user["id"], d, penalty, r["user_id"], offered_by=None if mine else r["from_name"])
        store.run("INSERT INTO post_claims (post_id, user_id, task_id, created) VALUES (?, ?, ?, ?)",
                  post_id, user["id"], task_id, iso())
        n = r["claim_count"] + 1
        full = bool(r["slots"]) and n >= r["slots"]
        if not store.run("UPDATE posts SET status = CASE WHEN ? THEN 'claimed' ELSE status END, claimed_by = ?,"
                         " task_id = ?, decided_at = CASE WHEN ? THEN ? ELSE decided_at END WHERE id = ?"
                         " AND status = 'open'", full, user["id"], task_id, full, iso(), post_id).rowcount:
            raise TaskError("Too late: someone else just claimed it.", 409)
        if not mine:
            give.hand_over(store, r["source_task_id"], user["id"], user["name"])
    if not mine:
        many = r["slots"] != 1
        left = (f" {r['slots'] - n} of {r['slots']} left." if r["slots"] and not full else " That was the last one."
                if full else "") if many else ""
        notify.send(store, r["user_id"], f"{user['name']} claimed: {r['title']}", "It's on their list now." + left,
                    "/#board")
    return {"post": for_viewer(store, user["id"], store.one(SELECT + " WHERE p.id = ?", post_id)),
            "task": tasks.get(store, task_id)}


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
        """Post a task for anyone allowed to claim it (`projectId`: only that shared project's members). `slots`: how
        many claims in all (default 1, 0 no limit); `perPerson`: how many by one member (default 1, 0 no limit)."""
        return create(store, user, data)

    @rt.post("/api/board/{post_id}/claim")
    def post_claim(post_id: int, data: dict[str, Any] = Body(default={}), user: dict = Depends(current_user)):
        """Claim a post: it becomes a task on your list. You may change points, penalty or due."""
        return claim(store, user, post_id, data)

    @rt.post("/api/board/{post_id}/withdraw")
    def post_withdraw(post_id: int, user: dict = Depends(current_user)):
        return withdraw(store, user, post_id)

    return rt
