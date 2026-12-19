"""The Bounty HTTP server.

/api/*     people: the web app and CLI (session cookie or a bty_usr_ bearer token); each member sees their own data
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

from . import ai, apps, auth, bulk, changes, data_api, extras_api, filters, inbox, labels, ledger, members, notify, offers, projects, recur, reminders, scheduler, signup, streaks, summary, tasks
from .db import Store
from .version import API_VERSION, build

COOKIE = "bounty_session"
STATIC = Path(__file__).parent / "static"
SERVER_SETTINGS = ("ntfyServer", "ntfyToken", "publicUrl", "vapidSubject", "calendarUrl", "signup")  # the admin changes these
PERSONAL_SETTINGS = ("timezone", "reminderMinutes", "ntfyTopic")  # each member's own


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

    def admin(user: dict = Depends(current_user)) -> dict:
        if user["role"] != "admin":
            raise HTTPException(403, "Only the admin can do that.")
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
                "needsSetup": store.one("SELECT 1 FROM users") is None, "signup": signup.mode(store)}

    @app.post("/api/setup")
    def setup(resp: Response, name: str = Body(...), password: str = Body(...)):
        if store.one("SELECT 1 FROM users"):
            raise HTTPException(409, "Bounty is already set up. Log in instead.")
        auth.create_user(store, name, "admin", password)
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

    @app.post("/api/signup")
    def sign_up(resp: Response, name: str = Body(...), password: str = Body(...), join: str | None = Body(None),
                label: str = Body("")):
        """Create your own account (a member), as the server's `signup` mode allows, and log in."""
        signup.sign_up(store, name, password, join)
        token, user = auth.login(store, name, password, label or "signup")
        set_cookie(resp, token)
        return {"token": token, "user": user}

    @app.get("/api/signup/{token}")
    def check_join_link(token: str):
        """Whether a join link still works, and who made it: the sign-up page reads this before you sign up."""
        return signup.check_link(store, token)

    @app.post("/api/logout")
    def logout(request: Request, resp: Response):
        token = bearer(request) or request.cookies.get(COOKIE)
        if token:
            auth.logout(store, token)
        resp.delete_cookie(COOKIE)
        return {"ok": True}

    # --- people ------------------------------------------------------------------------------------
    # Reads take an optional `member` (a user id): yourself by default, or someone you review.

    def member_of(user: dict, member: int | None) -> int:
        return members.target(store, user, member)

    @app.get("/api/me")
    def me(user: dict = Depends(current_user)):
        """`hasPartner` means "has a reviewer"; `reviewees` are the members you review."""
        return members.me(store, user)

    @app.get("/api/users")
    def users(_: dict = Depends(current_user)):
        return [auth.user_dict(r) for r in store.all("SELECT * FROM users ORDER BY id")]

    @app.post("/api/users")
    def add_user(user: dict = Depends(admin), name: str = Body(...), password: str = Body(...),
                 role: str = Body("partner")):
        """Before members: add the partner. Now: add a member and make them your reviewer."""
        if role != "partner":
            raise HTTPException(400, "You can only add a partner here. Use /api/members to add a member.")
        if members.has_reviewer(store, user["id"]):
            raise HTTPException(409, "You already have a reviewer.")
        m = members.add(store, user, name, password)
        members.set_reviewer(store, user, m["id"])
        return auth.user_dict(members.get_user(store, m["id"]))

    @app.delete("/api/users/{user_id}")
    def remove_user(user_id: int, user: dict = Depends(admin)):
        members.remove(store, user, user_id)
        return {"ok": True}

    @app.get("/api/members")
    def list_members(_: dict = Depends(current_user)):
        """Everyone with an account (names, roles, reviewers): to pick a reviewer or offer someone a task."""
        return members.list_members(store)

    @app.post("/api/members")
    def add_member(user: dict = Depends(admin), name: str = Body(...), password: str = Body(...)):
        return members.add(store, user, name, password)

    @app.delete("/api/members/{user_id}")
    def remove_member(user_id: int, user: dict = Depends(admin)):
        members.remove(store, user, user_id)
        return {"ok": True}

    @app.get("/api/join-links")
    def list_join_links(user: dict = Depends(current_user)):
        """Your join links (the admin: everyone's)."""
        return signup.list_links(store, user)

    @app.post("/api/join-links")
    def create_join_link(user: dict = Depends(current_user), label: str = Body("", embed=True)):
        """A single-use link that lets someone sign up, for JOIN_DAYS days. The token is shown only now."""
        return signup.create_link(store, user, label)

    @app.delete("/api/join-links/{link_id}")
    def revoke_join_link(link_id: int, user: dict = Depends(current_user)):
        signup.revoke_link(store, user, link_id)
        return {"ok": True}

    @app.put("/api/reviewer")
    def set_reviewer(user: dict = Depends(current_user), reviewer: int | str = Body(..., embed=True)):
        """Name your reviewer (a member's id or name). Not while they still have decisions of yours to make."""
        members.set_reviewer(store, user, reviewer)
        return members.me(store, user)

    @app.delete("/api/reviewer")
    def clear_reviewer(user: dict = Depends(current_user)):
        members.set_reviewer(store, user, None)
        return members.me(store, user)

    @app.get("/api/wallet")
    def wallet(member: int | None = None, user: dict = Depends(current_user)):
        return ledger.wallet(store, member_of(user, member))

    @app.get("/api/ledger")
    def history(limit: int = 100, before: int | None = None, app_id: int | None = None, member: int | None = None,
                user: dict = Depends(current_user)):
        return ledger.history(store, member_of(user, member), limit, before, app_id)

    @app.post("/api/ledger/adjust")
    def adjust(user: dict = Depends(current_user), points: float = Body(...), note: str = Body(...),
               member: int | None = None):
        """A bonus or a fine: by a reviewer for a member they review, or by a member without a reviewer."""
        uid = member_of(user, member)
        if uid == user["id"] and members.has_reviewer(store, uid):
            raise HTTPException(403, "Your reviewer makes manual adjustments.")
        if not note.strip():
            raise HTTPException(400, "Say why, in a note.")
        ledger.record(store, uid, "adjust", points, note=note.strip())
        if uid != user["id"]:
            notify.send(store, uid, f"{'Bonus' if points > 0 else 'Fine'}: {points:+g} points", note, "/")
        return ledger.wallet(store, uid)

    @app.get("/api/summary")
    def get_summary(member: int | None = None, user: dict = Depends(current_user)):
        """Wallet, counts and badges in one call. `rev` moves on any write: poll it, refetch when it moves."""
        return summary.summary(store, user, member=member_of(user, member))

    @app.get("/api/tasks")
    def list_tasks(status: str | None = None, project: str | None = None, tag: str | None = None,
                   q: str | None = None, limit: int = 500, offset: int = 0, member: int | None = None,
                   projectId: int | None = None, sectionId: int | None = None, parentId: int | None = None,
                   priority: int | None = None, sort: str | None = None, user: dict = Depends(current_user)):
        """projectId=0 means tasks with no project; sort is due (default), position or priority."""
        return tasks.list_tasks(store, member_of(user, member), status, project, tag, q, limit, offset,
                                projectId, sectionId, parentId, priority, sort)

    @app.get("/api/review")
    def review_queue(user: dict = Depends(current_user)):
        """What waits on you as a reviewer, across every member you review: finished tasks and change requests."""
        ids = members.reviewee_ids(store, user["id"])
        return {"tasks": tasks.review_queue(store, user),
                "changes": [c for c in changes.list_changes(store, user, "pending") if c["userId"] in ids]}

    @app.get("/api/streaks")
    def list_streaks(ended: bool = False, member: int | None = None, user: dict = Depends(current_user)):
        """One entry per repeating task: streak, best, "N of the last 10" and recent outcomes."""
        return streaks.list_streaks(store, member_of(user, member), ended)

    @app.get("/api/facets")
    def facets(member: int | None = None, user: dict = Depends(current_user)):
        return tasks.facets(store, member_of(user, member))

    @app.post("/api/tasks")
    def create_task(data: dict[str, Any] = Body(...), member: int | None = None, user: dict = Depends(current_user)):
        """Add a task to your list, or (`member`) to the list of someone you review."""
        return tasks.create(store, user, data, member)

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: int, user: dict = Depends(current_user)):
        return tasks.to_dict(tasks.visible(store, user, task_id))

    @app.patch("/api/tasks/{task_id}")
    def edit_task(task_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """The task as saved, plus `change`: a request to the reviewer for any part that needed approval."""
        task, change = changes.edit(store, user, task_id, data)
        return {**task, "change": change}

    @app.delete("/api/tasks/{task_id}")
    def delete_task(task_id: int, user: dict = Depends(current_user)):
        change = changes.delete(store, user, task_id)
        return {"ok": True, "deleted": change is None, "change": change}

    @app.get("/api/changes")
    def list_changes(status: str | None = "pending", member: int | None = None, user: dict = Depends(current_user)):
        """Yours and those waiting on you as a reviewer; with `member`, only that member's."""
        return changes.list_changes(store, user, status or None, member)

    @app.post("/api/changes/{change_id}/approve")
    def approve_change(change_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return changes.approve(store, user, change_id, note)

    @app.post("/api/changes/{change_id}/deny")
    def deny_change(change_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return changes.deny(store, user, change_id, note)

    @app.post("/api/changes/{change_id}/cancel")
    def cancel_change(change_id: int, user: dict = Depends(current_user)):
        return changes.cancel(store, user, change_id)

    def task_and_wallet(task: dict) -> dict:
        return {"task": task, "wallet": ledger.wallet(store, task["userId"])}

    @app.post("/api/tasks/{task_id}/done")
    def done(task_id: int, user: dict = Depends(current_user)):
        return task_and_wallet(tasks.complete(store, user, task_id))

    @app.post("/api/tasks/{task_id}/undo")
    def undo(task_id: int, user: dict = Depends(current_user)):
        return task_and_wallet(tasks.undo(store, user, task_id))

    @app.post("/api/tasks/{task_id}/approve")
    def approve(task_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return task_and_wallet(tasks.review(store, user, task_id, True, note))

    @app.post("/api/tasks/{task_id}/reject")
    def reject(task_id: int, user: dict = Depends(current_user), note: str = Body("", embed=True)):
        return task_and_wallet(tasks.review(store, user, task_id, False, note))

    # --- inbox: quick capture, points later (each member's own) ----------------------------------

    @app.get("/api/capture")
    def list_capture(status: str = "open", member: int | None = None, user: dict = Depends(current_user)):
        return inbox.list_items(store, member_of(user, member), status)

    @app.post("/api/capture")
    def add_capture(user: dict = Depends(current_user), text: str = Body(...), idem_key: str | None = Body(None),
                    parse: bool = Body(True), at: str | None = Body(None)):
        return inbox.add(store, user, text, idem_key, parse, at)

    @app.post("/api/parse")
    def parse_line(user: dict = Depends(current_user), text: str = Body(..., embed=True)):
        """Preview how a line would be read. Changes nothing."""
        return inbox.read_line(store, user, text)

    @app.post("/api/capture/{item_id}/file")
    def file_capture(item_id: int, user: dict = Depends(current_user),
                     data: dict[str, Any] = Body(default_factory=dict)):
        parse = data.pop("parse", True)
        return inbox.file(store, user, item_id, data, parse)

    @app.delete("/api/capture/{item_id}")
    def discard_capture(item_id: int, user: dict = Depends(current_user)):
        return inbox.discard(store, user, item_id)

    # --- offers: other people propose tasks, the recipient decides ---------------------------------

    @app.get("/api/offers")
    def list_offers(status: str | None = None, member: int | None = None, user: dict = Depends(current_user)):
        """Offers to you and the ones you sent; with `member`, the offers to that member."""
        return offers.list_offers(store, user, status, member)

    @app.post("/api/offers")
    def send_offer(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """Offer a task to another member (`to`: an id or a name; left out, the one member you review)."""
        return offers.from_member(store, user, data)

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
    def list_invites(user: dict = Depends(current_user)):
        return offers.list_invites(store, user)

    @app.post("/api/invites")
    def create_invite(user: dict = Depends(current_user), label: str = Body(..., embed=True)):
        return offers.create_invite(store, user, label)

    @app.delete("/api/invites/{invite_id}")
    def revoke_invite(invite_id: int, user: dict = Depends(current_user)):
        offers.revoke_invite(store, user, invite_id)
        return {"ok": True}

    # An invite token (bty_inv_) reaches only these two routes: no account, no reading, just offering to the
    # member who made the link.
    def invite(token: str):
        found = offers.invite_for(store, token)
        if not found:
            raise HTTPException(404, "This link isn't valid any more. Ask for a new one.")
        return found

    @app.get("/api/inbox/{token}")
    def inbox_info(token: str):
        found = invite(token)
        return {"label": found["label"], "owner": members.name_of(store, found["user_id"])}

    @app.post("/api/inbox/{token}")
    def inbox_offer(token: str, data: dict[str, Any] = Body(...)):
        return offers.from_guest(store, invite(token), data)

    @app.get("/api/apps")
    def list_apps(member: int | None = None, user: dict = Depends(current_user)):
        """Your paired apps (or a reviewed member's), and every pairing code still waiting for someone."""
        return {"apps": apps.list_apps(store, member_of(user, member)), "pending": apps.pending_pairs(store)}

    @app.post("/api/apps/approve")
    def approve_app(user: dict = Depends(current_user), code: str = Body(...), approve: bool = Body(True)):
        """Approve a pairing code: the app spends your points from now on."""
        return apps.approve(store, user, code, approve)

    @app.delete("/api/apps/{app_id}")
    def revoke_app(app_id: int, user: dict = Depends(current_user)):
        apps.revoke(store, user, app_id)
        return {"ok": True}

    # --- settings: each member's own, plus the server's (the admin's to change) ----------------------

    def read_settings(user: dict) -> dict:
        s = store.settings()
        out = {k: s.get(k) for k in SERVER_SETTINGS}
        out["signup"] = signup.mode(store)
        if user["role"] != "admin":
            out["ntfyToken"] = None  # a secret; members see only that the server has one
        for k in PERSONAL_SETTINGS:
            out[k] = store.user_setting(user["id"], k)
        out["ntfyOwnerTopic"] = out["ntfyTopic"]
        out["ntfyPartnerTopic"] = store.user_setting(members.reviewer_of(store, user["id"]), "ntfyTopic")
        return out

    @app.get("/api/settings")
    def get_settings(user: dict = Depends(current_user)):
        """Your timezone, reminderMinutes and ntfyTopic, and the server's settings. `ntfyOwnerTopic` is your topic
        and `ntfyPartnerTopic` your reviewer's (from before members)."""
        return read_settings(user)

    @app.patch("/api/settings")
    def patch_settings(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        reviewer = members.reviewer_of(store, user["id"])
        for k, v in data.items():
            if k not in (*SERVER_SETTINGS, *PERSONAL_SETTINGS, "ntfyOwnerTopic", "ntfyPartnerTopic"):
                raise HTTPException(400, f"Unknown setting {k!r}.")
            if k in SERVER_SETTINGS and user["role"] != "admin":
                raise HTTPException(403, f"Only the admin changes {k}.")
            if k == "signup":
                signup.check_mode(v)
            if k == "reminderMinutes" and v is not None and (not isinstance(v, int) or not 0 <= v <= 10080):
                raise HTTPException(400, "reminderMinutes must be 0 to 10080.")
            if k == "timezone" and v:
                try:
                    recur.zone(v)
                except recur.RuleError as e:
                    raise HTTPException(400, str(e)) from None
            if k == "ntfyPartnerTopic":  # from before members: the owner set the partner's topic
                if reviewer is None:
                    raise HTTPException(409, "You have no reviewer.")
                if user["role"] != "admin":
                    raise HTTPException(403, "Your reviewer sets their own ntfyTopic.")
        for k, v in data.items():
            v = v if v != "" else None
            if k in SERVER_SETTINGS:
                store.set_setting(k, v)
            elif k == "ntfyPartnerTopic":
                store.set_user_setting(reviewer, "ntfyTopic", v)
            else:
                store.set_user_setting(user["id"], "ntfyTopic" if k == "ntfyOwnerTopic" else k, v)
        return read_settings(user)

    @app.get("/api/notifications")
    def notifications(since: int = 0, user: dict = Depends(current_user)):
        return notify.since(store, user["id"], since)

    @app.post("/api/notifications/test")
    def test_notification(user: dict = Depends(current_user)):
        notify.send(store, user["id"], "Bounty test", "Notifications work.", "/")
        return {"ok": True}

    @app.get("/api/push/key")
    def push_key(_: dict = Depends(current_user)):
        return {"key": notify.vapid_public_key(store)}

    @app.post("/api/push/subscribe")
    def push_subscribe(sub: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        notify.subscribe(store, user["id"], sub)
        return {"ok": True}

    @app.post("/api/push/unsubscribe")
    def push_unsubscribe(endpoint: str = Body(..., embed=True), user: dict = Depends(current_user)):
        notify.unsubscribe(store, endpoint, user["id"])
        return {"ok": True}

    ai.mount(app, store, current_user)  # optional Claude API features: /api/ai*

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
        return {"id": app_["id"], "name": app_["name"]}

    @app.get("/api/v1/wallet")
    def v1_wallet(app_: dict = Depends(current_app)):
        """The wallet of the member who paired this app, and no one else's."""
        return ledger.wallet(store, app_["userId"])

    @app.post("/api/v1/spend")
    def v1_spend(app_: dict = Depends(current_app), spends: list[dict[str, Any]] = Body(..., embed=True)):
        return apps.spend(store, app_, spends)

    app.include_router(data_api.router(store, current_user))  # export, import, templates, backups, feed links
    app.include_router(projects.router(store, current_user))  # projects, sections, /api/structure, task move
    app.include_router(labels.router(store, current_user))
    app.include_router(extras_api.router(store, current_user))  # comments, attachments, activity
    app.include_router(reminders.router(store, current_user))  # /api/reminders, /api/tasks/{id}/reminders
    from . import insights
    app.include_router(insights.router(store, current_user))  # /api/insights, /api/goals (goals, days off)
    app.include_router(filters.router(store, current_user))  # /api/filter(s), /api/search
    app.include_router(bulk.router(store, current_user))  # POST /api/tasks/bulk

    if STATIC.is_dir():
        app.mount("/", Static(directory=STATIC, html=True), name="web")
    return app
