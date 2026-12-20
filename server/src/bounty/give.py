"""Giving a task you already have to someone else: drop it on a person (an offer) or on "Anyone" (a board post).

    your open task --give--> a pending offer / an open post made from it (it remembers the task: source_task_id)
        accepted / claimed   your task leaves your list (hand_over); theirs is a new task, given by you
        declined / withdrawn your task simply stays yours
        you finish or delete your task first: the offer / post is taken back when they try to accept it (stale)

Until it's accepted the task is still yours: its due time, penalty and reminders work as before. The usual rules
hold (offers.py, board.py): you may give only to someone who lets you offer them tasks, or who shares the task's
project with you. A repeating task can't be given (an offer is one task). The offer carries the title, notes,
points, labels and due time, and the project only when it is a shared one you're both in (your own project names
are yours). No penalty unless you name one: you chose your own penalty, not theirs.
"""

import json
from typing import Any

from . import activity, board, members, offers, sharing, tasks
from .db import Store, points
from .tasks import TaskError

ANYONE = "anyone"

def _lookup(store: Store, user: dict, name: str):
    """A member for a typed `+name`: the exact name, else the one member whose name (or first name) it is in any
    case. None if nobody, or more than one, fits."""
    name = name.strip()
    try:
        return members.find(store, name, user)
    except members.AccessError:
        pass
    rows = store.all("SELECT id FROM users WHERE (disabled IS NULL OR disabled = 0) AND id != ? AND (name = ? COLLATE NOCASE"
                     " OR name LIKE ? ESCAPE '\\')", user["id"], name,
                     name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + " %")
    exact = [r for r in rows if members.name_of(store, r["id"]).lower() == name.lower()]
    pick = exact if len(exact) == 1 else rows
    if len(pick) != 1:
        return None
    try:
        return members.find(store, pick[0]["id"], user)
    except members.AccessError:
        return None


def people(store: Store, user_id: int) -> list[str]:
    """The names of the members you could give a task to: they added you, chose you as partner, or share a project
    with you (open accounts, no blocks either way), by name."""
    from . import sharing
    rows = store.all("SELECT id, name FROM users WHERE id != ? AND (disabled IS NULL OR disabled = 0) ORDER BY name"
                     " COLLATE NOCASE", user_id)
    return [r["name"] for r in rows if not members.blocked_either(store, user_id, r["id"])
            and (members.may_offer(store, user_id, r["id"]) or sharing.co_members(store, user_id, r["id"]))]


def who(store: Store, user: dict, name: str) -> dict:
    """What a typed `+name` means, for the quick-add preview: {toId, toName} (toId None: anyone), plus `toError`
    when it can't go to them (a task in a project you share with them still can)."""
    if name.strip().lower() == ANYONE:
        return {"toId": None, "toName": ANYONE}
    r = _lookup(store, user, name)
    if r is None:
        return {"toId": None, "toName": name, "toError": f"No member called {name}."}
    out = {"toId": r["id"], "toName": r["name"]}
    if r["id"] == user["id"]:
        out["toError"] = "That's you. Leave out the +name for your own task."
    elif not members.may_offer(store, user["id"], r["id"]):
        out["toError"] = (f"{r['name']} hasn't added you, so you can only give them tasks in a project you share.")
    return out


def pending(store: Store, task_id: int) -> dict | None:
    r = store.one(f"SELECT {tasks.GIVEN_SQL} FROM tasks WHERE id = ?", task_id)
    return tasks.given_dict(r["given"]) if r else None


def _shared_project(store: Store, r, user_id: int, to: int | None) -> int | None:
    """The task's project, when it's a shared one the recipient is in too (to None: anyone, so shared with someone)."""
    pid = r["project_id"]
    if pid is None:
        return None
    if to is None:
        return pid if len(sharing.people(store, pid)) > 1 else None
    return pid if sharing.is_member(store, user_id, pid) and sharing.is_member(store, to, pid) else None


def give(store: Store, user: dict, task_id: int, data: dict[str, Any]) -> dict:
    """Offer (or post, `to` "anyone") an open task of yours. Returns {offer} or {post}, and the task."""
    data = data or {}
    unknown = set(data) - {"to", "penalty", "idem_key", "notes"}
    if unknown:
        raise TaskError(f"Can't give with {', '.join(sorted(unknown))}. Say `to`, and maybe `penalty` or `notes`.")
    r = tasks.visible(store, user, task_id)
    if r["user_id"] != user["id"]:
        raise TaskError(f"No task #{task_id}.", 404)
    idem = str(data.get("idem_key") or "")[:100]
    if idem:  # a retry: the same answer
        o = store.one("SELECT * FROM offers WHERE idem_key = ? AND from_user_id = ? AND source_task_id = ?",
                      idem, user["id"], task_id)
        if o is not None:
            return {"offer": offers.to_dict(o), "task": tasks.get(store, task_id)}
        p = store.one(board.SELECT + " WHERE p.idem_key = ? AND p.user_id = ? AND p.source_task_id = ?",
                      idem, user["id"], task_id)
        if p is not None:
            return {"post": board.to_dict(p), "task": tasks.get(store, task_id)}
    if r["status"] != "open":
        raise TaskError("Only an open task can be given.", 409)
    if r["rrule"]:
        raise TaskError("A repeating task can't be given: an offer is one task. Add one round for them instead.")
    if (g := pending(store, task_id)) is not None:
        who = "up for grabs" if g["to"] == ANYONE else f"offered to {g['to']}"
        raise TaskError(f"It's already {who}. Take that back first.", 409)
    to_raw = data.get("to")
    anyone = str(to_raw or "").strip().lower() == ANYONE
    body: dict[str, Any] = {"title": r["title"], "notes": data.get("notes", r["notes"]), "points": points(r["points"]),
                            "tags": json.loads(r["tags"]), "due": r["due"]}
    if data.get("penalty") not in (None, ""):
        body["penalty"] = data["penalty"]
    if data.get("idem_key"):
        body["idem_key"] = data["idem_key"]
    with store.tx():
        if anyone:
            if (pid := _shared_project(store, r, user["id"], None)) is not None:
                body["projectId"] = pid
            out = {"post": board.create(store, user, body, source_task_id=task_id)}
            name = ANYONE
        else:
            found = _lookup(store, user, str(to_raw)) if isinstance(to_raw, str) and to_raw.strip() else None
            to = found["id"] if found is not None else offers.recipient(store, user, to_raw)
            if (pid := _shared_project(store, r, user["id"], to)) is not None:
                body["projectId"] = pid
            out = {"offer": offers.from_member(store, user, {**body, "to": to}, source_task_id=task_id)}
            name = members.name_of(store, to)
        activity.record(store, user["id"], user["id"], "given", task_id, to=name)
    return {**out, "task": tasks.get(store, task_id)}


def stale(store: Store, source_task_id: int | None) -> bool:
    """Is the task an offer or post was made from finished or gone (so it can't be handed over any more)?"""
    if source_task_id is None:
        return False
    r = store.one("SELECT status FROM tasks WHERE id = ?", source_task_id)
    return r is None or r["status"] != "open"


def hand_over(store: Store, source_task_id: int | None, to_id: int, to_name: str) -> None:
    """The offer or post was accepted: the giver's own task leaves their list (archived if it has ledger history)."""
    if source_task_id is None:
        return
    r = store.one("SELECT * FROM tasks WHERE id = ?", source_task_id)
    if r is None or r["status"] != "open":
        return
    tasks.delete(store, source_task_id)
    activity.record(store, r["user_id"], to_id, "handed over", source_task_id, title=r["title"], to=to_name)


def router(store: Store, current_user):
    from fastapi import APIRouter, Body, Depends

    rt = APIRouter()

    @rt.post("/api/tasks/{task_id}/give")
    def post_give(task_id: int, data: dict[str, Any] = Body(default_factory=dict), user: dict = Depends(current_user)):
        """Give an open task of yours to someone (`to`: a member's id or name: an offer they accept or not) or to
        anyone (`to`: "anyone": a board post, first to claim it). It stays yours until then; once accepted or
        claimed it leaves your list."""
        return give(store, user, task_id, data)

    return rt
