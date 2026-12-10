"""/api routes for what hangs off a task: comments, attachments, and the activity log.

Mounted with one `include_router` in app.py. Every route takes the people login (`current_user`), so app tokens
(bty_app_) and invite tokens (bty_inv_) never reach them. Access follows the task: its member and their reviewer.
"""

from collections.abc import Callable

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import FileResponse

from . import activity, attachments, comments, members
from .db import Store


def router(store: Store, current_user: Callable) -> APIRouter:
    r = APIRouter()
    attachments.sweep(store)  # files left behind by tasks deleted since the last start

    # --- comments ----------------------------------------------------------------------------------

    @r.get("/api/tasks/{task_id}/comments")
    def list_comments(task_id: int, user: dict = Depends(current_user)):
        return comments.list_comments(store, user, task_id)

    @r.post("/api/tasks/{task_id}/comments")
    def add_comment(task_id: int, user: dict = Depends(current_user), body: str = Body(..., embed=True)):
        return comments.add(store, user, task_id, body)

    @r.patch("/api/comments/{comment_id}")
    def edit_comment(comment_id: int, user: dict = Depends(current_user), body: str = Body(..., embed=True)):
        return comments.edit(store, user, comment_id, body)

    @r.delete("/api/comments/{comment_id}")
    def delete_comment(comment_id: int, user: dict = Depends(current_user)):
        return comments.delete(store, user, comment_id)

    # --- attachments -------------------------------------------------------------------------------

    @r.get("/api/tasks/{task_id}/attachments")
    def list_attachments(task_id: int, user: dict = Depends(current_user)):
        return attachments.list_for_task(store, user, task_id)

    @r.post("/api/tasks/{task_id}/attachments")
    async def upload(task_id: int, request: Request, name: str = "file", comment: int | None = None,
                     user: dict = Depends(current_user)):
        """The body is the file itself; `name` is its name (shown only) and Content-Type its type."""
        length = request.headers.get("content-length")
        return await attachments.receive(store, user, task_id, name, request.headers.get("content-type"),
                                         request.stream(), int(length) if length and length.isdigit() else None,
                                         comment)

    @r.get("/api/attachments/limits")
    def upload_limits(_: dict = Depends(current_user)):
        return attachments.limits(store)

    @r.patch("/api/attachments/limits")
    def set_upload_limit(user: dict = Depends(current_user), maxMB: int | None = Body(..., embed=True)):
        return attachments.set_limit(store, user, maxMB)

    @r.get("/api/attachments/{att_id}/info")
    def attachment_info(att_id: int, user: dict = Depends(current_user)):
        return attachments.to_dict(attachments.visible(store, user, att_id))

    @r.get("/api/attachments/{att_id}")
    def download(att_id: int, user: dict = Depends(current_user)):
        path, a = attachments.file_for(store, user, att_id)
        return FileResponse(path, media_type=attachments.media_type(a), headers=attachments.download_headers(a))

    @r.delete("/api/attachments/{att_id}")
    def delete_attachment(att_id: int, user: dict = Depends(current_user)):
        return attachments.delete(store, user, att_id)

    # --- activity ----------------------------------------------------------------------------------

    @r.get("/api/activity")
    def feed(task: int | None = None, limit: int = 50, before: int | None = None, member: int | None = None,
             user: dict = Depends(current_user)):
        """Your activity (or, as their reviewer, `member`'s), newest first. Page with `before`."""
        if task is not None:
            return activity.for_task(store, user, task, limit, before)
        return activity.feed(store, members.target(store, user, member), None, limit, before)

    @r.get("/api/tasks/{task_id}/activity")
    def task_activity(task_id: int, limit: int = 50, before: int | None = None, user: dict = Depends(current_user)):
        return activity.for_task(store, user, task_id, limit, before)

    return r


def export_doc(store: Store, user_id: int) -> dict:
    """The parts of a JSON export that come from here (attachments as metadata: the files aren't in it)."""
    return {"comments": comments.export(store, user_id), "attachments": attachments.export(store, user_id),
            "activity": activity.export(store, user_id)}

