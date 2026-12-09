"""The Bounty HTTP server.

/api/*     people: the web app and CLI (session cookie or a bty_usr_ bearer token)
/api/v1/*  paired apps: wallet and spend only (bty_app_ bearer token); the contract is sdk/openapi.yaml
/          the web app (PWA) from static/

The calendar feed (/cal/<token>.ics) is not served here: it has its own listener, see calendar_feed.py.
"""

import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import apps, auth, changes, data_api, inbox, ledger, notify, offers, recur, scheduler, streaks, summary, tasks
from .db import Store
from .version import API_VERSION, build

COOKIE = "bounty_session"
STATIC = Path(__file__).parent / "static"
PUBLIC_SETTINGS = ("ntfyServer", "ntfyOwnerTopic", "ntfyPartnerTopic", "ntfyToken", "publicUrl",
                   "reminderMinutes", "vapidSubject", "timezone", "calendarUrl")


class Static(StaticFiles):
    """The web app's files. There is no build step to put hashes in file names, so every file is revalidated
    (a 304 costs a few bytes on the LAN) and an upgrade shows up on the next load, never a mix of old and new
    modules. The service worker keeps the shell for offline use."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["cache-control"] = "no-cache"
        return resp


def data_dir() -> Path:
    return Path(os.environ.get("BOUNTY_DATA", Path.home() / ".bounty"))


def create_app(db_path: str | Path | None = None, run_scheduler: bool = True) -> FastAPI:
    store = Store(db_path or data_dir() / "bounty.db")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(scheduler.run(store)) if run_scheduler else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title="Bounty", version=str(API_VERSION), lifespan=lifespan)
    app.state.store = store
    # Paired apps may be web pages on other origins; they authenticate with a header, never a cookie.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
                       allow_credentials=False)

    # Answers to GET /api/* carry an ETag; a client that sends it back gets 304 and no body. Phones on
    # cellular and the poller then pay only for what changed.
    @app.middleware("http")
    async def etag(request: Request, call_next):
        resp = await call_next(request)
        if (request.method != "GET" or not request.url.path.startswith("/api/") or resp.status_code != 200
                or resp.headers.get("content-type", "") != "application/json"):
            return resp
        body = b"".join([chunk async for chunk in resp.body_iterator])
        tag = '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'
        headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
        headers.update({"etag": tag, "cache-control": "no-cache"})
        if tag in request.headers.get("if-none-match", ""):
            return Response(status_code=304, headers={"etag": tag, "cache-control": "no-cache"})
        return Response(body, status_code=200, headers=headers, media_type="application/json")

    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.exception_handler(ValueError)
    async def value_error(_: Request, e: ValueError):
        return JSONResponse({"detail": str(e)}, status_code=getattr(e, "status", 400))

    # --- auth dependencies -------------------------------------------------------------------------

    def bearer(request: Request) -> str | None:
        h = request.headers.get("authorization", "")
        return h[7:].strip() if h.lower().startswith("bearer ") else None

    def current_user(request: Request) -> dict:
        token = bearer(request) or request.cookies.get(COOKIE)
        user = auth.user_for(store, token)
        if not user:
            if token and token.startswith(auth.APP_PREFIX):
                raise HTTPException(403, "App tokens can only use /api/v1 (wallet and spend).")
            raise HTTPException(401, "Log in to Bounty first.")
        return user

    def owner(user: dict = Depends(current_user)) -> dict:
        if user["role"] != "owner":
            raise HTTPException(403, "Only the owner can do that.")
        return user

    def current_app(request: Request) -> dict:
        token = bearer(request)
        app_ = apps.app_for(store, token)
        if not app_:
            raise HTTPException(401, "This app isn't paired with Bounty, or its pairing was revoked.")
        return app_

    def set_cookie(resp: Response, token: str) -> None:
        resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=400 * 86400)

    # --- public ------------------------------------------------------------------------------------

    @app.get("/api/hello")
    def hello():
        return {"app": "bounty", "api": API_VERSION, "build": build(),
                "needsSetup": store.one("SELECT 1 FROM users") is None}

    @app.post("/api/setup")
    def setup(resp: Response, name: str = Body(...), password: str = Body(...)):
        if store.one("SELECT 1 FROM users"):
            raise HTTPException(409, "Bounty is already set up. Log in instead.")
        auth.create_user(store, name, "owner", password)
        token, user = auth.login(store, name, password, "setup")
        set_cookie(resp, token)
        return {"token": token, "user": user}

    @app.post("/api/login")
    def login(resp: Response, name: str = Body(...), password: str = Body(...), label: str = Body("")):
        got = auth.login(store, name, password, label)
        if not got:
            raise HTTPException(401, "Wrong name or password.")
        set_cookie(resp, got[0])
        return {"token": got[0], "user": got[1]}

    @app.post("/api/logout")
    def logout(request: Request, resp: Response):
        token = bearer(request) or request.cookies.get(COOKIE)
        if token:
            auth.logout(store, token)
        resp.delete_cookie(COOKIE)
        return {"ok": True}

    # --- people ------------------------------------------------------------------------------------

    @app.get("/api/me")
    def me(user: dict = Depends(current_user)):
        return {"user": user, "hasPartner": auth.has_partner(store)}

    @app.get("/api/users")
    def users(_: dict = Depends(current_user)):
        return [auth.user_dict(r) for r in store.all("SELECT * FROM users ORDER BY id")]

    @app.post("/api/users")
    def add_user(_: dict = Depends(owner), name: str = Body(...), password: str = Body(...),
                 role: str = Body("partner")):
        if role != "partner":
            raise HTTPException(400, "You can only add a partner.")
        if auth.has_partner(store):
            raise HTTPException(409, "Bounty already has an accountability partner.")
        return auth.create_user(store, name, role, password)

    @app.delete("/api/users/{user_id}")
    def remove_user(user_id: int, _: dict = Depends(owner)):
        r = store.one("SELECT role FROM users WHERE id = ?", user_id)
        if not r or r["role"] != "partner":
            raise HTTPException(404, "No such partner.")
        if store.one("SELECT 1 FROM tasks WHERE status = 'done'"):
            raise HTTPException(409, "Tasks are still waiting for this partner's review.")
        if store.one("SELECT 1 FROM changes WHERE status = 'pending'"):
            raise HTTPException(409, "Change requests are still waiting for this partner's decision.")
        store.run("DELETE FROM users WHERE id = ?", user_id)
        return {"ok": True}

    @app.get("/api/wallet")
    def wallet(_: dict = Depends(current_user)):
        return ledger.wallet(store)

    @app.get("/api/ledger")
    def history(limit: int = 100, before: int | None = None, app_id: int | None = None,
                _: dict = Depends(current_user)):
        return ledger.history(store, limit, before, app_id)

    @app.post("/api/ledger/adjust")
    def adjust(user: dict = Depends(current_user), points: float = Body(...), note: str = Body(...)):
        if user["role"] == "owner" and auth.has_partner(store):
            raise HTTPException(403, "Your partner makes manual adjustments.")
        if not note.strip():
            raise HTTPException(400, "Say why, in a note.")
        ledger.record(store, "adjust", points, note=note.strip())
        if user["role"] == "partner":
            notify.send(store, "owner", f"{'Bonus' if points > 0 else 'Fine'}: {points:+g} points", note, "/")
        return ledger.wallet(store)

    @app.get("/api/summary")
    def get_summary(user: dict = Depends(current_user)):
        """Wallet, counts and badges in one call. `rev` moves on any write: poll it, refetch when it moves."""
        return summary.summary(store, user)

    @app.get("/api/tasks")
    def list_tasks(status: str | None = None, project: str | None = None, tag: str | None = None,
                   q: str | None = None, limit: int = 500, offset: int = 0, _: dict = Depends(current_user)):
        return tasks.list_tasks(store, status, project, tag, q, limit, offset)

    @app.get("/api/streaks")
    def list_streaks(ended: bool = False, _: dict = Depends(current_user)):
        """One entry per repeating task: streak, best, "N of the last 10" and recent outcomes."""
        return streaks.list_streaks(store, ended)

    @app.get("/api/facets")
    def facets(_: dict = Depends(current_user)):
        return tasks.facets(store)

    @app.post("/api/tasks")
    def create_task(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return tasks.create(store, user, data)

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: int, _: dict = Depends(current_user)):
        return tasks.get(store, task_id)

    @app.patch("/api/tasks/{task_id}")
    def edit_task(task_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """The task as saved, plus `change`: a request to the partner for any part that needed approval."""
        task, change = changes.edit(store, user, task_id, data)
        return {**task, "change": change}

    @app.delete("/api/tasks/{task_id}")
    def delete_task(task_id: int, user: dict = Depends(current_user)):
        change = changes.delete(store, user, task_id)
        return {"ok": True, "deleted": change is None, "change": change}

    @app.get("/api/changes")
    def list_changes(status: str | None = "pending", _: dict = Depends(current_user)):
        return changes.list_changes(store, status or None)

    @app.post("/api/changes/{change_id}/approve")
    def approve_change(change_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return changes.approve(store, user, change_id, note)

    @app.post("/api/changes/{change_id}/deny")
    def deny_change(change_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return changes.deny(store, user, change_id, note)

    @app.post("/api/changes/{change_id}/cancel")
    def cancel_change(change_id: int, user: dict = Depends(current_user)):
        return changes.cancel(store, user, change_id)

    @app.post("/api/tasks/{task_id}/done")
    def done(task_id: int, user: dict = Depends(current_user)):
        return {"task": tasks.complete(store, user, task_id), "wallet": ledger.wallet(store)}

    @app.post("/api/tasks/{task_id}/undo")
    def undo(task_id: int, user: dict = Depends(current_user)):
        return {"task": tasks.undo(store, user, task_id), "wallet": ledger.wallet(store)}

    @app.post("/api/tasks/{task_id}/approve")
    def approve(task_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return {"task": tasks.review(store, user, task_id, True, note), "wallet": ledger.wallet(store)}

    @app.post("/api/tasks/{task_id}/reject")
    def reject(task_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return {"task": tasks.review(store, user, task_id, False, note), "wallet": ledger.wallet(store)}

    # --- inbox: quick capture, points later (owner only) ----------------------------------------

    @app.get("/api/capture")
    def list_capture(status: str = "open", _: dict = Depends(owner)):
        return inbox.list_items(store, status)

    @app.post("/api/capture")
    def add_capture(user: dict = Depends(owner), text: str = Body(...), idem_key: str | None = Body(None),
                    parse: bool = Body(True), at: str | None = Body(None)):
        return inbox.add(store, user, text, idem_key, parse, at)

    @app.post("/api/parse")
    def parse_line(_: dict = Depends(owner), text: str = Body(..., embed=True)):
        """Preview how a line would be read. Changes nothing."""
        return inbox.read_line(store, text)

    @app.post("/api/capture/{item_id}/file")
    def file_capture(item_id: int, user: dict = Depends(owner), data: dict[str, Any] = Body(default_factory=dict)):
        parse = data.pop("parse", True)
        return inbox.file(store, user, item_id, data, parse)

    @app.delete("/api/capture/{item_id}")
    def discard_capture(item_id: int, _: dict = Depends(owner)):
        return inbox.discard(store, item_id)

    # --- offers: other people propose tasks, the owner decides --------------------------------------

    @app.get("/api/offers")
    def list_offers(status: str | None = None, user: dict = Depends(current_user)):
        return offers.list_offers(store, user, status)

    @app.post("/api/offers")
    def send_offer(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        return offers.from_partner(store, user, data)

    @app.post("/api/offers/{offer_id}/accept")
    def accept_offer(offer_id: int, user: dict = Depends(current_user),
                     changes: dict[str, Any] = Body(default_factory=dict)):
        return offers.accept(store, user, offer_id, changes)

    @app.post("/api/offers/{offer_id}/decline")
    def decline_offer(offer_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return offers.decline(store, user, offer_id, note)

    @app.post("/api/offers/{offer_id}/withdraw")
    def withdraw_offer(offer_id: int, user: dict = Depends(current_user)):
        return offers.withdraw(store, user, offer_id)

    @app.get("/api/invites")
    def list_invites(_: dict = Depends(owner)):
        return offers.list_invites(store)

    @app.post("/api/invites")
    def create_invite(_: dict = Depends(owner), label: str = Body(..., embed=True)):
        return offers.create_invite(store, label)

    @app.delete("/api/invites/{invite_id}")
    def revoke_invite(invite_id: int, _: dict = Depends(owner)):
        offers.revoke_invite(store, invite_id)
        return {"ok": True}

    # An invite token (bty_inv_) reaches only these two routes: no account, no reading, just offering.
    def invite(token: str):
        found = offers.invite_for(store, token)
        if not found:
            raise HTTPException(404, "This link isn't valid any more. Ask for a new one.")
        return found

    @app.get("/api/inbox/{token}")
    def inbox_info(token: str):
        found = invite(token)
        return {"label": found["label"], "owner": store.one("SELECT name FROM users WHERE role = 'owner'")["name"]}

    @app.post("/api/inbox/{token}")
    def inbox_offer(token: str, data: dict[str, Any] = Body(...)):
        return offers.from_guest(store, invite(token), data)

    @app.get("/api/apps")
    def list_apps(_: dict = Depends(current_user)):
        return {"apps": apps.list_apps(store), "pending": apps.pending_pairs(store)}

    @app.post("/api/apps/approve")
    def approve_app(_: dict = Depends(owner), code: str = Body(...), approve: bool = Body(True)):
        return apps.approve(store, code, approve)

    @app.delete("/api/apps/{app_id}")
    def revoke_app(app_id: int, _: dict = Depends(owner)):
        apps.revoke(store, app_id)
        return {"ok": True}

    @app.get("/api/settings")
    def get_settings(_: dict = Depends(owner)):
        s = store.settings()
        return {k: s.get(k) for k in PUBLIC_SETTINGS}

    @app.patch("/api/settings")
    def patch_settings(data: dict[str, Any] = Body(...), _: dict = Depends(owner)):
        for k, v in data.items():
            if k not in PUBLIC_SETTINGS:
                raise HTTPException(400, f"Unknown setting {k!r}.")
            if k == "reminderMinutes" and v is not None and (not isinstance(v, int) or not 0 <= v <= 10080):
                raise HTTPException(400, "reminderMinutes must be 0 to 10080.")
            if k == "timezone" and v:
                try:
                    recur.zone(v)
                except recur.RuleError as e:
                    raise HTTPException(400, str(e)) from None
            store.set_setting(k, v if v != "" else None)
        return get_settings(None)

    @app.get("/api/notifications")
    def notifications(since: int = 0, user: dict = Depends(current_user)):
        return notify.since(store, user["role"], since)

    @app.post("/api/notifications/test")
    def test_notification(user: dict = Depends(current_user)):
        notify.send(store, user["role"], "Bounty test", "Notifications work.", "/")
        return {"ok": True}

    @app.get("/api/push/key")
    def push_key(_: dict = Depends(current_user)):
        return {"key": notify.vapid_public_key(store)}

    @app.post("/api/push/subscribe")
    def push_subscribe(sub: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        notify.subscribe(store, user["id"], sub)
        return {"ok": True}

    @app.post("/api/push/unsubscribe")
    def push_unsubscribe(endpoint: str = Body(..., embed=True), _: dict = Depends(current_user)):
        notify.unsubscribe(store, endpoint)
        return {"ok": True}

    # --- paired apps (/api/v1) ---------------------------------------------------------------------

    @app.get("/api/v1/hello")
    def v1_hello():
        return {"app": "bounty", "api": API_VERSION}

    @app.post("/api/v1/pair")
    def v1_pair(name: str = Body(..., embed=True)):
        return apps.start_pair(store, name)

    @app.post("/api/v1/pair/{pair_id}/claim")
    def v1_claim(pair_id: str):
        return apps.claim(store, pair_id)

    @app.get("/api/v1/me")
    def v1_me(app_: dict = Depends(current_app)):
        return app_

    @app.get("/api/v1/wallet")
    def v1_wallet(_: dict = Depends(current_app)):
        return ledger.wallet(store)

    @app.post("/api/v1/spend")
    def v1_spend(app_: dict = Depends(current_app), spends: list[dict[str, Any]] = Body(..., embed=True)):
        return apps.spend(store, app_, spends)

    app.include_router(data_api.router(store, current_user))  # export, import, templates, backups, feed links

    if STATIC.is_dir():
        app.mount("/", Static(directory=STATIC, html=True), name="web")
    return app
