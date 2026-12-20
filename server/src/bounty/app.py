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

from . import accounts, ai, apps, auth, bulk, comeback, data_api, edits, extras_api, failures, filters, inbox, labels, ledger, members, notify, offers, projects, recur, reminders, scheduler, signup, streaks, summary, tasks
from .db import Store
from .throttle import Limits
from .version import API_VERSION, build

COOKIE = "bounty_session"
OTHERS = "bounty_accounts"  # this device's other signed-in accounts (their session tokens, dot-separated)
MAX_ACCOUNTS = 6
STATIC = Path(__file__).parent / "static"
SERVER_SETTINGS = ("ntfyServer", "ntfyToken", "publicUrl", "vapidSubject", "calendarUrl", "signup",
                   "memberList")  # the admin changes these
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
    limits = app.state.limits = Limits()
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
        headers = {"retry-after": str(e.retry_after)} if getattr(e, "retry_after", None) else None
        return JSONResponse({"detail": str(e)}, status_code=getattr(e, "status", 400), headers=headers)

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
        if request.method != "GET" and not request.url.path.endswith("/fired"):
            comeback.touch(store, user["id"])  # a write is being here; background polls are reads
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

    def addr(request: Request) -> str:
        return request.client.host if request.client else ""

    def agent(request: Request) -> str:
        return request.headers.get("user-agent", "")

    def session_hash(request: Request) -> str | None:
        token = bearer(request) or request.cookies.get(COOKIE)
        return auth.token_hash(token) if token else None

    # --- several accounts on one device -------------------------------------------------------------
    # The browser (or the Android or Mac app's web view) keeps one current session in COOKIE and the others it signed
    # in to in OTHERS, both httpOnly. Switching swaps them; logging out of one moves to the next. Bearer tokens (the
    # CLI) don't take part: the CLI has one login per config.

    def device_tokens(request: Request) -> tuple[str | None, list[str]]:
        cur = request.cookies.get(COOKIE)
        others = [t for t in (request.cookies.get(OTHERS) or "").split(".") if t.startswith(auth.USER_PREFIX)]
        return cur, others

    def set_others(resp: Response, tokens: list[str]) -> None:
        seen, keep = set(), []
        for t in tokens:
            u = auth.user_for(store, t)
            if u and u["id"] not in seen:
                seen.add(u["id"])
                keep.append(t)
        if keep:
            resp.set_cookie(OTHERS, ".".join(keep[:MAX_ACCOUNTS]), httponly=True, samesite="strict",
                            max_age=400 * 86400)
        else:
            resp.delete_cookie(OTHERS)

    def signed_in(request: Request, resp: Response, token: str, keep: bool) -> None:
        """Make `token` this device's current session; with `keep`, the one it replaces stays signed in."""
        cur, others = device_tokens(request)
        if keep and cur and cur != token:
            others = [cur, *others]
        elif cur and cur != token:
            auth.logout(store, cur)  # replaced, not kept: that sign-in ends
        new_user = auth.user_for(store, token)
        set_others(resp, [t for t in others if t != token and (auth.user_for(store, t) or {}).get("id")
                          != (new_user or {}).get("id")])
        set_cookie(resp, token)

    # --- public ------------------------------------------------------------------------------------

    @app.get("/api/hello")
    def hello():
        return {"app": "bounty", "api": API_VERSION, "build": build(),
                "needsSetup": store.one("SELECT 1 FROM users") is None, "signup": signup.mode(store)}

    @app.post("/api/setup")
    def setup(request: Request, resp: Response, name: str = Body(...), password: str = Body(...)):
        if store.one("SELECT 1 FROM users"):
            raise HTTPException(409, "Bounty is already set up. Log in instead.")
        auth.create_user(store, name, "admin", password)
        token, user = auth.login(store, name, password, "setup", agent(request))
        comeback.touch(store, user["id"])
        set_cookie(resp, token)
        return {"token": token, "user": user}

    @app.post("/api/login")
    def login(request: Request, resp: Response, name: str = Body(...), password: str = Body(...),
              label: str = Body(""), keep: bool = Body(False)):
        """Log in. `keep`: stay signed in to this device's current account too (switch with /api/device/switch).
        Too many wrong passwords for a name, or from one address, answer 429 for a while."""
        key = " ".join(name.split()).lower()
        limits.login_name.check(key)
        limits.login_addr.check(addr(request))
        got = auth.login(store, name, password, label, agent(request))
        if not got:
            limits.login_name.hit(key)
            limits.login_addr.hit(addr(request))
            raise HTTPException(401, "Wrong name or password.")
        limits.login_name.clear(key)
        comeback.touch(store, got[1]["id"])
        signed_in(request, resp, got[0], keep)
        return {"token": got[0], "user": got[1]}

    @app.post("/api/signup")
    def sign_up(request: Request, resp: Response, name: str = Body(...), password: str = Body(...),
                join: str | None = Body(None), label: str = Body(""), keep: bool = Body(False)):
        """Create your own account (a member), as the server's `signup` mode allows, and log in."""
        limits.signup_addr.check(addr(request))
        limits.signup_addr.hit(addr(request))
        signup.sign_up(store, name, password, join)
        token, user = auth.login(store, name, password, label or "signup", agent(request))
        signed_in(request, resp, token, keep)
        return {"token": token, "user": user}

    @app.get("/api/password/reset/{token}")
    def check_reset(token: str):
        """Whether a password reset link still works, and whose it is (the reset page reads this)."""
        return accounts.check_reset(store, token)

    @app.post("/api/password/reset")
    def use_reset(request: Request, resp: Response, token: str = Body(...), password: str = Body(...)):
        """Set a new password with a reset link (bty_reset_, from the admin), and log in. Every other sign-in of
        that member ends."""
        limits.reset_addr.check(addr(request))
        try:
            user = accounts.use_reset(store, token, password)
        except members.AccessError:
            limits.reset_addr.hit(addr(request))
            raise
        t = auth.start_session(store, user["id"], "reset", agent(request))
        signed_in(request, resp, t, False)
        return {"token": t, "user": user}

    @app.get("/api/signup/{token}")
    def check_join_link(token: str):
        """Whether a join link still works, and who made it: the sign-up page reads this before you sign up."""
        return signup.check_link(store, token)

    @app.post("/api/logout")
    def logout(request: Request, resp: Response):
        """End this sign-in. If this device is signed in to other accounts, the next one becomes current
        (`switchedTo`)."""
        token = bearer(request)
        if token:
            auth.logout(store, token)
            return {"ok": True}
        cur, others = device_tokens(request)
        if cur:
            auth.logout(store, cur)
        for i, t in enumerate(others):
            u = auth.user_for(store, t)
            if u:
                set_cookie(resp, t)
                set_others(resp, others[i + 1:])
                return {"ok": True, "switchedTo": u}
        resp.delete_cookie(COOKIE)
        resp.delete_cookie(OTHERS)
        return {"ok": True, "switchedTo": None}

    @app.get("/api/device/accounts")
    def device_accounts(request: Request):
        """The accounts this device is signed in to: the current one first."""
        cur, others = device_tokens(request)
        out, seen = [], set()
        for t in ([cur] if cur else []) + others:
            u = auth.user_for(store, t)
            if u and u["id"] not in seen:
                seen.add(u["id"])
                out.append({**u, "current": t == cur})
        return out

    @app.post("/api/device/switch")
    def device_switch(request: Request, resp: Response, userId: int = Body(..., embed=True)):
        """Make another account this device is signed in to the current one."""
        cur, others = device_tokens(request)
        for t in others:
            u = auth.user_for(store, t)
            if u and u["id"] == userId:
                set_cookie(resp, t)
                set_others(resp, [x for x in ([cur] if cur else []) + others if x != t])
                return {"user": u}
        raise HTTPException(404, "This device isn't signed in to that account. Log in to it first.")

    # --- people ------------------------------------------------------------------------------------
    # Reads take an optional `member` (a user id) for older clients: it must be yourself. Nobody reads anyone else's
    # data; an accountability partner hears only about missed tasks (failures.py).

    def member_of(user: dict, member: int | None) -> int:
        return members.target(store, user, member)

    @app.get("/api/me")
    def me(user: dict = Depends(current_user)):
        """`partner` is your accountability partner; `partnerOf` the members who chose you as theirs."""
        return members.me(store, user)

    @app.patch("/api/me")
    def edit_me(user: dict = Depends(current_user), name: str = Body(..., embed=True)):
        """Change your name. You log in with it; names are unique, ignoring case."""
        accounts.rename(store, user, name)
        return members.me(store, auth.user_dict(members.get_user(store, user["id"])))

    @app.post("/api/password")
    def change_password(request: Request, user: dict = Depends(current_user), current: str = Body(...),
                        new: str = Body(...)):
        """Change your password. Your other sign-ins end; this one stays."""
        key = f"user:{user['id']}"
        limits.password_user.check(key)
        try:
            return accounts.change_password(store, user, current, new, session_hash(request))
        except members.AccessError:
            limits.password_user.hit(key)
            raise

    @app.post("/api/password/reset-links")
    def make_reset_link(user: dict = Depends(admin), member: int | str = Body(..., embed=True)):
        """Admin: a single-use link (24 hours) that lets a member set a new password. Shown only now."""
        return accounts.create_reset(store, user, member)

    @app.get("/api/sessions")
    def list_sessions(request: Request, user: dict = Depends(current_user)):
        """Where you're signed in. `current` is this one."""
        return accounts.sessions(store, user, session_hash(request))

    @app.delete("/api/sessions/{session_id}")
    def end_session(session_id: int, user: dict = Depends(current_user)):
        accounts.end_session(store, user, session_id)
        return {"ok": True}

    @app.post("/api/sessions/end-others")
    def end_other_sessions(request: Request, user: dict = Depends(current_user)):
        """Sign out everywhere but here."""
        return {"ended": accounts.end_other_sessions(store, user, session_hash(request))}

    @app.post("/api/account/close")
    def close_own(user: dict = Depends(current_user), password: str = Body(..., embed=True)):
        """Close your own account (the admin hands over the role first). Your data is kept; the admin can reopen it."""
        return accounts.close(store, user, user["id"], password)

    @app.delete("/api/account")
    def delete_own(user: dict = Depends(current_user), password: str = Body(..., embed=True)):
        """Delete your account, if it has no data of its own (otherwise close it)."""
        accounts.delete_own(store, user, password)
        return {"ok": True}

    @app.post("/api/members/{user_id}/close")
    def close_member(user_id: int, user: dict = Depends(admin)):
        """Admin: close a member's account. They can't sign in; nothing is charged or sent; their data stays."""
        return accounts.close(store, user, user_id)

    @app.post("/api/members/{user_id}/reopen")
    def reopen_member(user_id: int, user: dict = Depends(admin)):
        return accounts.reopen(store, user, user_id)

    @app.post("/api/admin/hand-over")
    def hand_over(user: dict = Depends(admin), member: int | str = Body(...), password: str = Body(...)):
        """Make another member the admin; you become a member."""
        return accounts.hand_over(store, user, member, password)

    @app.get("/api/backups/mine")
    def my_backups(_: dict = Depends(current_user)):
        """The server's backups (names and dates), to get your own data back from one."""
        return accounts.my_backups(store)

    @app.get("/api/backups/{name}/export")
    def export_from_backup(name: str, user: dict = Depends(current_user)):
        """Your data as it was in a backup, as a Bounty JSON export: import it to get open tasks back."""
        import json as _json
        doc = accounts.export_from_backup(store, user, name)
        return Response(_json.dumps(doc, indent=1), media_type="application/json",
                        headers={"content-disposition": f'attachment; filename="bounty-{name[:-3]}-mine.json"'})

    @app.get("/api/users")
    def users(user: dict = Depends(current_user)):
        """Older name for the member list."""
        return [auth.user_dict(m) for m in store.all("SELECT * FROM users ORDER BY id")
                if m["id"] in {x["id"] for x in members.list_members(store, user)}]

    @app.post("/api/users")
    def add_user(user: dict = Depends(admin), name: str = Body(...), password: str = Body(...),
                 role: str = Body("partner")):
        """Before members: add the partner. Now: add a member and ask them to be your accountability partner (they
        accept when they log in)."""
        if role != "partner":
            raise HTTPException(400, "You can only add a partner here. Use /api/members to add a member.")
        if members.partner_of(store, user["id"]) is not None:
            raise HTTPException(409, "You already have a partner.")
        m = members.add(store, user, name, password)
        members.set_partner(store, user, m["id"])
        return auth.user_dict(members.get_user(store, m["id"]))

    @app.delete("/api/users/{user_id}")
    def remove_user(user_id: int, user: dict = Depends(admin)):
        members.remove(store, user, user_id)
        return {"ok": True}

    @app.get("/api/members")
    def list_members(user: dict = Depends(current_user)):
        """Everyone with an account: to pick a partner or add a contact. `canOffer`: they added you, so you may offer
        them tasks; `isContact`: you added them."""
        return members.list_members(store, user)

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

    @app.put("/api/partner")
    def set_partner(user: dict = Depends(current_user), partner: int | str = Body(..., embed=True)):
        """Name your accountability partner (a member's id or name). They hear when you miss a task, except tasks
        labelled private, and nothing else. They're told when you change or drop them."""
        members.set_partner(store, user, partner)
        return members.me(store, user)

    @app.delete("/api/partner")
    def clear_partner(user: dict = Depends(current_user)):
        members.set_partner(store, user, None)
        return members.me(store, user)

    @app.post("/api/partner/requests/{member}/accept")
    def accept_partner(member: str, user: dict = Depends(current_user)):
        """Agree to be `member`'s accountability partner."""
        return members.answer_partner(store, user, member, True)

    @app.post("/api/partner/requests/{member}/decline")
    def decline_partner(member: str, user: dict = Depends(current_user)):
        return members.answer_partner(store, user, member, False)

    @app.delete("/api/partner/of/{member}")
    def stop_partnering(member: str, user: dict = Depends(current_user)):
        """Stop being `member`'s accountability partner. They're told."""
        return members.stop_partnering(store, user, member)

    @app.get("/api/blocks")
    def list_blocks(user: dict = Depends(current_user)):
        """The members you blocked."""
        return members.blocks(store, user)

    @app.post("/api/blocks")
    def block(user: dict = Depends(current_user), member: int | str = Body(..., embed=True)):
        """Block a member: no partnership, contact, offers, shared projects or focus sessions between you. They
        aren't told."""
        return members.block(store, user, member)

    @app.delete("/api/blocks/{member}")
    def unblock(member: str, user: dict = Depends(current_user)):
        return members.unblock(store, user, member)

    @app.get("/api/contacts")
    def list_contacts(user: dict = Depends(current_user)):
        """The members you added: they (and your partner) may offer you tasks."""
        return members.contacts(store, user)

    @app.post("/api/contacts")
    def add_contact(user: dict = Depends(current_user), member: int | str = Body(..., embed=True)):
        return members.add_contact(store, user, member)

    @app.delete("/api/contacts/{member}")
    def remove_contact(member: str, user: dict = Depends(current_user)):
        return members.remove_contact(store, user, member)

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
        """A correction to your own wallet, with a note (the ledger is append-only: this is how mistakes are fixed)."""
        uid = member_of(user, member)
        if not note.strip():
            raise HTTPException(400, "Say why, in a note.")
        ledger.record(store, uid, "adjust", points, note=note.strip())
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

    @app.get("/api/streaks")
    def list_streaks(ended: bool = False, member: int | None = None, user: dict = Depends(current_user)):
        """One entry per repeating task: streak, best, "N of the last 10" and recent outcomes."""
        return streaks.list_streaks(store, member_of(user, member), ended)

    @app.get("/api/facets")
    def facets(member: int | None = None, user: dict = Depends(current_user)):
        return tasks.facets(store, member_of(user, member))

    @app.post("/api/tasks")
    def create_task(data: dict[str, Any] = Body(...), member: int | None = None, user: dict = Depends(current_user)):
        """Add a task to your list. (Someone else's list takes an offer.)"""
        return tasks.create(store, user, data, member)

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: int, user: dict = Depends(current_user)):
        return tasks.to_dict(tasks.visible(store, user, task_id))

    @app.patch("/api/tasks/{task_id}")
    def edit_task(task_id: int, data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        """The task as saved."""
        return edits.edit(store, user, task_id, data)

    @app.delete("/api/tasks/{task_id}")
    def delete_task(task_id: int, user: dict = Depends(current_user)):
        edits.delete(store, user, task_id)
        return {"ok": True, "deleted": True}

    def task_and_wallet(task: dict) -> dict:
        return {"task": task, "wallet": ledger.wallet(store, task["userId"])}

    @app.post("/api/tasks/{task_id}/done")
    def done(task_id: int, user: dict = Depends(current_user)):
        return task_and_wallet(tasks.complete(store, user, task_id))

    @app.post("/api/tasks/{task_id}/undo")
    def undo(task_id: int, user: dict = Depends(current_user)):
        return task_and_wallet(tasks.undo(store, user, task_id))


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
        """Offer a task to another member (`to`: an id or a name) who added you as a contact, or chose you as partner."""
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
        """Your paired apps, and every pairing code still waiting for someone."""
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
        out["memberList"] = members.list_mode(store)
        if user["role"] != "admin":
            out["ntfyToken"] = None  # a secret; members see only that the server has one
        for k in PERSONAL_SETTINGS:
            out[k] = store.user_setting(user["id"], k)
        out["ntfyOwnerTopic"] = out["ntfyTopic"]
        return out

    @app.get("/api/settings")
    def get_settings(user: dict = Depends(current_user)):
        """Your timezone, reminderMinutes and ntfyTopic, and the server's settings. `ntfyOwnerTopic` is your topic
        (from before members)."""
        return read_settings(user)

    @app.patch("/api/settings")
    def patch_settings(data: dict[str, Any] = Body(...), user: dict = Depends(current_user)):
        for k, v in data.items():
            if k not in (*SERVER_SETTINGS, *PERSONAL_SETTINGS, "ntfyOwnerTopic"):
                raise HTTPException(400, f"Unknown setting {k!r}.")
            if k in SERVER_SETTINGS and user["role"] != "admin":
                raise HTTPException(403, f"Only the admin changes {k}.")
            if k == "signup":
                signup.check_mode(v)
            if k == "memberList" and v not in (None, "", *members.LIST_MODES):
                raise HTTPException(400, f"memberList must be one of {', '.join(members.LIST_MODES)}.")
            if k == "reminderMinutes" and v is not None and (not isinstance(v, int) or not 0 <= v <= 10080):
                raise HTTPException(400, "reminderMinutes must be 0 to 10080.")
            if k == "timezone" and v:
                try:
                    recur.zone(v)
                except recur.RuleError as e:
                    raise HTTPException(400, str(e)) from None
        for k, v in data.items():
            v = v if v != "" else None
            if k in SERVER_SETTINGS:
                store.set_setting(k, v)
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
        """The wallet of the member who paired this app, and no one else's. With the allowance on, canSpend
        follows its gate (allowance.py), so apps that only know the wallet obey it too."""
        return allowance.app_wallet(store, app_["userId"])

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
    from . import guide
    app.include_router(guide.router(store, current_user))  # /api/guide: the in-app walk-through
    app.include_router(bulk.router(store, current_user))  # POST /api/tasks/bulk
    from . import recovery
    app.include_router(recovery.router(store, current_user))  # /api/allowance/settings, /api/tasks/{id}/replan
    app.include_router(comeback.router(store, current_user))  # /api/comeback, /api/active, /api/week/plan
    from . import allowance, avoidance, bundles, work
    app.include_router(avoidance.router(store, current_user))  # /api/avoidance, I'm stuck: /api/tasks/{id}/stuck
    app.include_router(failures.router(store, current_user))  # /api/failures, /api/partner/failures
    app.include_router(work.router(store, current_user))  # work sessions: /api/tasks/{id}/start, /api/work/*
    app.include_router(bundles.router(store, current_user))  # temptation bundles: /api/tasks/{id}/bundles
    from . import board, sharing
    app.include_router(sharing.router(store, current_user))  # shared projects: /api/projects/{id}/shared, /members
    app.include_router(board.router(store, current_user))  # the bounty board: /api/board
    from . import give
    app.include_router(give.router(store, current_user))  # POST /api/tasks/{id}/give: an offer or post from a task
    app.include_router(allowance.router(store, current_user, current_app))  # /api/allowance, /api/pause, /api/v1/allowance, /api/v1/usage

    if STATIC.is_dir():
        app.mount("/", Static(directory=STATIC, html=True), name="web")
    return app
