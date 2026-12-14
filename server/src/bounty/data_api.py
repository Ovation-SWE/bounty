"""/api routes for your data: export, import, templates, backups and calendar feed links.

The feed itself is not here: it is served only by the calendar listener (calendar_feed.create_calendar_app).
Who may call these is decided in access.py.
"""

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response

from . import access, backup, calendar_feed, exports, importer, templates
from .db import Store, now


def router(store: Store, current_user: Callable) -> APIRouter:
    r = APIRouter()

    def data_user(user: dict = Depends(current_user)) -> dict:
        return access.data_user(user)

    def admin(user: dict = Depends(current_user)) -> dict:
        return access.admin(user)

    # --- export / import ---------------------------------------------------------------------------

    @r.get("/api/export")
    def export(format: str = "json", user: dict = Depends(data_user)):
        stamp = f"{now():%Y%m%d}"
        if format == "json":
            return Response(exports.dumps(exports.export_json(store, user)), media_type="application/json",
                            headers={"content-disposition": f'attachment; filename="bounty-export-{stamp}.json"'})
        if format == "csv":
            return Response(exports.export_csv(store, user), media_type="text/csv; charset=utf-8",
                            headers={"content-disposition": f'attachment; filename="bounty-tasks-{stamp}.csv"'})
        raise HTTPException(400, "format must be json or csv.")

    @r.post("/api/import")
    async def import_(request: Request, format: str = "auto", defaultPoints: float | None = None,
                      penalty: float | None = None, project: str | None = None, filename: str | None = None,
                      dryRun: bool = False, user: dict = Depends(data_user)):
        """The body is the file itself: a Todoist CSV or a Bounty JSON export."""
        body = await request.body()
        if len(body) > importer.MAX_BYTES:
            raise HTTPException(413, "That file is too big to import (5 MB at most).")
        return await asyncio.to_thread(importer.run, store, user, body, format, defaultPoints, penalty, project,
                                       filename, dryRun)

    # --- templates ---------------------------------------------------------------------------------

    @r.get("/api/templates")
    def list_templates(user: dict = Depends(data_user)):
        return templates.list_templates(store, user)

    @r.post("/api/templates")
    def save_template(user: dict = Depends(data_user), name: str = Body(...), taskIds: list[int] | None = Body(None),
                      project: str | None = Body(None), replace: bool = Body(False)):
        return templates.save(store, user, name, taskIds, project, replace)

    @r.post("/api/templates/{ref}/apply")
    def apply_template(ref: str, user: dict = Depends(data_user), data: dict[str, Any] = Body(default_factory=dict)):
        return templates.apply(store, user, ref, data.get("project"), data.get("idem_key"))

    @r.post("/api/templates/{ref}/share")
    def share_template(ref: str, user: dict = Depends(data_user), to: int | str = Body(..., embed=True)):
        """Give a member a copy of your template (someone who added you, or shares a project with you)."""
        return templates.share(store, user, ref, to)

    @r.delete("/api/templates/{ref}")
    def delete_template(ref: str, user: dict = Depends(data_user)):
        return templates.delete(store, user, ref)

    # --- backups -----------------------------------------------------------------------------------

    @r.get("/api/backups")
    def list_backups(_: dict = Depends(admin)):
        return backup.list_backups(store)

    @r.post("/api/backup")
    async def make_backup(_: dict = Depends(admin)):
        return await asyncio.to_thread(backup.now_backup, store)

    # --- calendar feed links -----------------------------------------------------------------------

    @r.get("/api/calendar/feeds")
    def list_feeds(user: dict = Depends(data_user)):
        return {"feeds": calendar_feed.list_feeds(store, user), "calendarUrl": store.setting("calendarUrl")}

    @r.post("/api/calendar/feeds")
    def create_feed(user: dict = Depends(data_user), privacy: str = Body("title", embed=True)):
        return calendar_feed.create(store, user, privacy)

    @r.patch("/api/calendar/feeds/{feed_id}")
    def set_feed_privacy(feed_id: int, user: dict = Depends(data_user), privacy: str = Body(..., embed=True)):
        return calendar_feed.set_privacy(store, user, feed_id, privacy)

    @r.post("/api/calendar/feeds/{feed_id}/regenerate")
    def regenerate_feed(feed_id: int, user: dict = Depends(data_user)):
        return calendar_feed.regenerate(store, user, feed_id)

    @r.delete("/api/calendar/feeds/{feed_id}")
    def revoke_feed(feed_id: int, user: dict = Depends(data_user)):
        return calendar_feed.revoke(store, user, feed_id)

    return r
