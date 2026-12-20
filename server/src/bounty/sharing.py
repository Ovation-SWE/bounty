"""Shared projects: a project its owner shares with other members, so a household or team can work from one list.

A project still has one owner (`projects.user_id`), who names it, adds sections, archives or deletes it, and decides
who it's shared with (`project_members`). Sharing gives nobody power over anyone else:

- Every task in a shared project still belongs to one member (its assignee) and pays into that member's wallet only.
  A member puts their own tasks in it (`projectId` on create, edit or move); `tasks._place` asks `usable` here.
- Giving a task to another member of the project is an offer with the project's id (offers.py): they accept it or
  not, as with any offer. Sharing a project counts as permission for that, between its members, inside it.
- An open task nobody has taken is a board post scoped to the project (board.py): any member of it may claim it.
- Members see each other's tasks in the project (`view`): title, assignee, due, points, status. Never a task
  labelled `private`, and nothing outside the project. Missed tasks still reach only the assignee's partner.

Only the project itself is shared, not its sub-projects. When someone leaves (or is removed), their tasks stay theirs
and leave the project, and their open posts in it are withdrawn. Deleting the project does the same for everyone.
"""

from collections.abc import Callable
from datetime import timedelta

from fastapi import APIRouter, Body, Depends

from . import members, notify
from .db import Store, iso, now, points
from .projects import ProjectError, to_dict as project_dict

RECENT_DAYS = 7  # finished tasks stay in the shared view this long


def is_member(store: Store, user_id: int, project_id: int) -> bool:
    """Owner, or shared with."""
    return bool(store.one("SELECT 1 FROM projects WHERE id = ? AND user_id = ?", project_id, user_id)
                or store.one("SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?", project_id, user_id))


def usable(store: Store, user_id: int, project_id: int):
    """The project, if `user_id` may put their tasks in it (their own, or one shared with them)."""
    r = store.one("SELECT * FROM projects WHERE id = ?", project_id)
    if not r or not is_member(store, user_id, project_id):
        raise ProjectError(f"No project #{project_id}.", 404)
    return r


def section_usable(store: Store, user_id: int, section_id: int):
    r = store.one("SELECT * FROM sections WHERE id = ?", section_id)
    if not r or not is_member(store, user_id, r["project_id"]):
        raise ProjectError(f"No section #{section_id}.", 404)
    return r


def people(store: Store, project_id: int) -> list[dict]:
    """Everyone in the project: the owner first, then in the order they were added."""
    p = store.one("SELECT p.user_id, u.name FROM projects p JOIN users u ON u.id = p.user_id WHERE p.id = ?", project_id)
    rest = store.all("SELECT u.id, u.name FROM project_members m JOIN users u ON u.id = m.user_id"
                     " WHERE m.project_id = ? ORDER BY m.created, u.id", project_id)
    return [{"id": p["user_id"], "name": p["name"], "owner": True}] + [
        {"id": r["id"], "name": r["name"], "owner": False} for r in rest]


def co_members(store: Store, a: int, b: int) -> bool:
    """Do `a` and `b` share any project (as owner or member)?"""
    return bool(store.one(
        "WITH mine(pid) AS (SELECT id FROM projects WHERE user_id = ? UNION SELECT project_id FROM project_members"
        " WHERE user_id = ?) SELECT 1 FROM mine WHERE pid IN (SELECT id FROM projects WHERE user_id = ?"
        " UNION SELECT project_id FROM project_members WHERE user_id = ?) LIMIT 1", a, a, b, b))


def joined(store: Store, user_id: int) -> list[dict]:
    """Projects others shared with `user_id` (not archived), for their sidebar. No parent: that's the owner's."""
    rows = store.all("SELECT p.* FROM project_members m JOIN projects p ON p.id = m.project_id"
                     " WHERE m.user_id = ? AND p.archived = 0 ORDER BY p.name COLLATE NOCASE", user_id)
    return [{**project_dict(r), "parentId": None} for r in rows]


def annotate(store: Store, user_id: int, projects: list[dict]) -> list[dict]:
    """Add `shared` (anyone besides the owner), `mine` (`user_id` owns it) and `people` to project dicts."""
    ids = [p["id"] for p in projects]
    shared = {r["project_id"] for r in store.all(
        f"SELECT DISTINCT project_id FROM project_members WHERE project_id IN ({','.join('?' * len(ids))})", *ids)} \
        if ids else set()
    for p in projects:
        p["mine"] = p["userId"] == user_id
        p["shared"] = p["id"] in shared
        p["people"] = people(store, p["id"]) if p["shared"] else []
    return projects


def sections_of_joined(store: Store, user_id: int) -> list[dict]:
    from .projects import section_dict
    return [section_dict(r) for r in store.all(
        "SELECT s.* FROM sections s JOIN project_members m ON m.project_id = s.project_id WHERE m.user_id = ?"
        " ORDER BY s.project_id, s.position, s.id", user_id)]


def _owned(store: Store, user: dict, project_id: int):
    r = store.one("SELECT * FROM projects WHERE id = ?", project_id)
    if not r or not is_member(store, user["id"], project_id):
        raise ProjectError(f"No project #{project_id}.", 404)
    return r


def share(store: Store, user: dict, project_id: int, who) -> list[dict]:
    """Share your project with another member. They're told, and can leave whenever they like."""
    p = _owned(store, user, project_id)
    if p["user_id"] != user["id"]:
        raise ProjectError("Only the project's owner shares it.", 403)
    m = members.find(store, who, user)
    if m["id"] == user["id"]:
        raise ProjectError("It's your project already.")
    added = store.run("INSERT OR IGNORE INTO project_members (project_id, user_id, added_by, created) VALUES (?, ?, ?, ?)",
                      project_id, m["id"], user["id"], iso()).rowcount
    if added:
        notify.send(store, m["id"], f"{user['name']} shared {p['name']} with you",
                    "You'll see it with your projects. Your tasks in it stay yours.", f"/#project/id:{project_id}")
    return people(store, project_id)


def leave(store: Store, project_id: int, user_id: int) -> int:
    """Take `user_id` out of the project: their tasks leave it (they keep them), their open posts in it go."""
    with store.tx():
        if not store.run("DELETE FROM project_members WHERE project_id = ? AND user_id = ?", project_id, user_id).rowcount:
            return 0
        moved = store.run("UPDATE tasks SET project_id = NULL, project = '', section_id = NULL"
                          " WHERE project_id = ? AND user_id = ?", project_id, user_id).rowcount
        store.run("UPDATE posts SET status = 'withdrawn', decided_at = ? WHERE project_id = ? AND user_id = ?"
                  " AND status = 'open'", iso(), project_id, user_id)
    return moved


def unshare(store: Store, user: dict, project_id: int, who) -> list[dict]:
    """The owner removes someone, or a member leaves (`who` is themselves)."""
    p = _owned(store, user, project_id)
    m = members.find(store, who)
    if m["id"] == p["user_id"]:
        raise ProjectError("The owner can't leave their own project. Delete it, or stop sharing it with the others.")
    if user["id"] not in (p["user_id"], m["id"]):
        raise ProjectError("Only the project's owner removes other people.", 403)
    if not leave(store, project_id, m["id"]):
        raise ProjectError(f"{m['name']} isn't in {p['name']}.", 404)
    if m["id"] != user["id"]:
        notify.send(store, m["id"], f"{user['name']} stopped sharing {p['name']} with you",
                    "Your tasks from it are still yours, with no project.", "/#browse")
    elif p["user_id"] != user["id"]:
        notify.send(store, p["user_id"], f"{user['name']} left {p['name']}", "", f"/#project/id:{project_id}")
    return people(store, project_id)


def _private_ids(store: Store, task_ids: list[int]) -> set[int]:
    if not task_ids:
        return set()
    return {r["task_id"] for r in store.all(
        "SELECT tl.task_id FROM task_labels tl JOIN labels l ON l.id = tl.label_id WHERE lower(l.name) = 'private'"
        f" AND tl.task_id IN ({','.join('?' * len(task_ids))})", *task_ids)}


def view(store: Store, user: dict, project_id: int) -> dict:
    """The project as its members see it: the people, every member's open tasks in it (and the ones finished in the
    last week), the open board posts in it and the offers still waiting to be accepted. Private tasks are left out."""
    from . import board, offers, tasks
    p = _owned(store, user, project_id)
    since = iso(now() - timedelta(days=RECENT_DAYS))
    rows = store.all("SELECT t.*, u.name AS member FROM tasks t JOIN users u ON u.id = t.user_id"
                     " WHERE t.project_id = ? AND (t.status = 'open' OR (t.status IN ('done', 'approved')"
                     " AND t.done_at >= ?)) ORDER BY t.status != 'open', t.due IS NULL, t.due, t.id", project_id, since)
    hidden = _private_ids(store, [r["id"] for r in rows])
    out = []
    for r in rows:
        if r["id"] in hidden and r["user_id"] != user["id"]:
            continue
        out.append({**tasks.to_dict(r), "member": r["member"], "mine": r["user_id"] == user["id"]})
    posts = [board.for_viewer(store, user["id"], r) for r in store.all(board.SELECT + " WHERE p.project_id = ? AND p.status = 'open'"
                                                 " ORDER BY p.due IS NULL, p.due, p.id", project_id)]
    waiting = [{**offers.to_dict(r), "toName": members.name_of(store, r["user_id"])} for r in store.all(
        "SELECT * FROM offers WHERE project_id = ? AND status = 'pending' ORDER BY id", project_id)]
    return {"project": {**project_dict(p), "mine": p["user_id"] == user["id"]}, "people": people(store, project_id),
            "tasks": out, "posts": posts, "offers": waiting,
            "points": points(sum(r["points"] for r in rows if r["status"] != "open" and r["id"] not in hidden))}


def on_delete(store: Store, project_id: int) -> None:
    """Before a shared project is deleted: withdraw its open posts (the rest follows the project)."""
    store.run("UPDATE posts SET status = 'withdrawn', decided_at = ? WHERE project_id = ? AND status = 'open'",
              iso(), project_id)


# --- routes ------------------------------------------------------------------------------------------------

def router(store: Store, current_user: Callable) -> APIRouter:
    rt = APIRouter()

    @rt.get("/api/projects/{project_id}/shared")
    def get_view(project_id: int, user: dict = Depends(current_user)):
        """A shared project as its members see it: people, everyone's tasks in it (not private ones), open posts,
        offers waiting."""
        return view(store, user, project_id)

    @rt.get("/api/projects/{project_id}/members")
    def get_people(project_id: int, user: dict = Depends(current_user)):
        _owned(store, user, project_id)
        return people(store, project_id)

    @rt.post("/api/projects/{project_id}/members")
    def post_member(project_id: int, member: int | str = Body(..., embed=True), user: dict = Depends(current_user)):
        """Share your project with a member (an id or a name)."""
        return share(store, user, project_id, member)

    @rt.delete("/api/projects/{project_id}/members/{member}")
    def delete_member(project_id: int, member: str, user: dict = Depends(current_user)):
        """Stop sharing with someone (the owner), or leave (yourself). Their tasks stay theirs, out of the project."""
        return unshare(store, user, project_id, member)

    return rt
