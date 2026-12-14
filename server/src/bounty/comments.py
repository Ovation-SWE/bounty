"""Comments on a task: a thread between a member and their reviewer.

A comment belongs to the task's member (`user_id`), whoever wrote it; `author_id` is who wrote it. Anyone who
can see the task (its member and their reviewer) can read and add comments, on a task of any status. Only the
author edits or deletes a comment. Deleting a comment deletes the files attached to it.
A new comment notifies the other side: the member when their reviewer writes, the reviewer when the member does.
"""

from . import activity, members, notify, tasks
from .db import Store, iso

MAX_BODY = 10000


class CommentError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def to_dict(r, attachments: list[dict] | None = None) -> dict:
    return {"id": r["id"], "taskId": r["task_id"], "userId": r["user_id"], "authorId": r["author_id"],
            "author": r["author"], "body": r["body"], "created": r["created"], "edited": r["edited"],
            "attachments": attachments or []}


def _clean(body) -> str:
    body = str(body or "").strip()
    if not body:
        raise CommentError("A comment needs some text.")
    if len(body) > MAX_BODY:
        raise CommentError(f"A comment can be at most {MAX_BODY} characters.")
    return body


def _get(store: Store, comment_id: int):
    return store.one("SELECT c.*, u.name AS author FROM comments c LEFT JOIN users u ON u.id = c.author_id"
                     " WHERE c.id = ?", comment_id)


def visible(store: Store, viewer: dict, comment_id: int):
    r = _get(store, comment_id)
    if not r or not members.can_view(store, viewer, r["user_id"]):
        raise CommentError(f"No comment #{comment_id}.", 404)
    return r


def _own(store: Store, user: dict, comment_id: int, verb: str):
    r = visible(store, user, comment_id)
    if r["author_id"] != user["id"]:
        raise CommentError(f"Only the person who wrote a comment {verb} it.", 403)
    return r


def list_comments(store: Store, viewer: dict, task_id: int) -> list[dict]:
    """A task's comments, oldest first, each with the files attached to it."""
    from . import attachments
    t = tasks.visible(store, viewer, task_id)
    files: dict[int, list[dict]] = {}
    for a in attachments.list_for_task(store, viewer, task_id, _checked=t):
        if a["commentId"]:
            files.setdefault(a["commentId"], []).append(a)
    return [to_dict(r, files.get(r["id"])) for r in store.all(
        "SELECT c.*, u.name AS author FROM comments c LEFT JOIN users u ON u.id = c.author_id"
        " WHERE c.task_id = ? AND c.user_id = ? ORDER BY c.id", task_id, t["user_id"])]


def add(store: Store, user: dict, task_id: int, body) -> dict:
    body = _clean(body)
    with store.tx():
        t = tasks.visible(store, user, task_id)
        cur = store.run("INSERT INTO comments (user_id, task_id, author_id, body, created) VALUES (?, ?, ?, ?, ?)",
                        t["user_id"], task_id, user["id"], body, iso())
        activity.record(store, t["user_id"], user["id"], "commented", task_id, commentId=cur.lastrowid)
        from . import avoidance
        avoidance.answered(store, task_id, user["id"])  # the reviewer's reply answers an "I'm stuck"
    other = t["user_id"] if user["id"] != t["user_id"] else members.reviewer_of(store, t["user_id"])
    if other is not None:
        notify.send(store, other, f"{user['name']} on “{t['title']}”", body[:200], f"/#review-{task_id}")
    return to_dict(_get(store, cur.lastrowid))


def edit(store: Store, user: dict, comment_id: int, body) -> dict:
    body = _clean(body)
    with store.tx():
        _own(store, user, comment_id, "edits")
        store.run("UPDATE comments SET body = ?, edited = ? WHERE id = ?", body, iso(), comment_id)
    return to_dict(_get(store, comment_id))


def delete(store: Store, user: dict, comment_id: int) -> dict:
    from . import attachments
    with store.tx():
        r = _own(store, user, comment_id, "deletes")
        store.run("DELETE FROM comments WHERE id = ?", comment_id)  # its attachment rows go with it
    attachments.sweep(store)
    return {"ok": True, "id": comment_id, "taskId": r["task_id"]}


def export(store: Store, user_id: int) -> list[dict]:
    return [to_dict(r) for r in store.all(
        "SELECT c.*, u.name AS author FROM comments c LEFT JOIN users u ON u.id = c.author_id"
        " WHERE c.user_id = ? ORDER BY c.id", user_id)]
