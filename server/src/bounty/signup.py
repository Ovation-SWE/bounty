"""Signing up: how people other than the admin get an account.

The admin picks the server's `signup` mode (a server setting):
    open    anyone who reaches the server can create an account (the default: Bounty usually sits on a
            private network, e.g. Tailscale)
    invite  only someone with a join link (a bty_join_ token) a member made
    closed  nobody; the admin adds members by hand
The first account is always made with /api/setup and is the admin; sign-ups are members.

A join link works once and lasts JOIN_DAYS. Any member can make one while sign-up isn't closed, so friends
can bring friends; the admin sees and revokes all of them, a member their own. Only a token's sha256 is
stored, and a join token reaches nothing but /api/signup.
"""

import hashlib
import secrets
from datetime import timedelta

from .auth import create_user
from .db import Store, iso, now
from .members import AccessError

JOIN_PREFIX = "bty_join_"
MODES = ("open", "invite", "closed")
DEFAULT_MODE = "open"
JOIN_DAYS = 7


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def mode(store: Store) -> str:
    m = store.setting("signup")
    return m if m in MODES else DEFAULT_MODE


def check_mode(value) -> None:
    if value not in (None, "", *MODES):
        raise AccessError(f"signup must be one of {', '.join(MODES)}.", 400)


# --- join links -------------------------------------------------------------------------------------

def link_dict(r) -> dict:
    return {"id": r["id"], "label": r["label"], "userId": r["user_id"], "created": r["created"],
            "expires": r["expires"], "usedBy": r["used_by"], "used": r["used"],
            "revoked": bool(r["revoked"]),
            "active": not r["revoked"] and r["used_by"] is None and r["expires"] > iso()}


def create_link(store: Store, user: dict, label: str = "") -> dict:
    if mode(store) == "closed":
        raise AccessError("Sign-up is closed on this server. The admin can open it in Settings › Members.", 409)
    token = JOIN_PREFIX + secrets.token_urlsafe(24)
    cur = store.run("INSERT INTO join_links (user_id, label, token_hash, created, expires) VALUES (?, ?, ?, ?, ?)",
                    user["id"], label.strip()[:60], _hash(token), iso(), iso(now() + timedelta(days=JOIN_DAYS)))
    return {**link_dict(store.one("SELECT * FROM join_links WHERE id = ?", cur.lastrowid)),
            "token": token, "path": f"/#join={token}"}


def list_links(store: Store, user: dict) -> list[dict]:
    if user["role"] == "admin":
        rows = store.all("SELECT * FROM join_links ORDER BY id DESC")
    else:
        rows = store.all("SELECT * FROM join_links WHERE user_id = ? ORDER BY id DESC", user["id"])
    return [link_dict(r) for r in rows]


def revoke_link(store: Store, user: dict, link_id: int) -> None:
    r = store.one("SELECT * FROM join_links WHERE id = ?", link_id)
    if not r or (r["user_id"] != user["id"] and user["role"] != "admin"):
        raise AccessError("No such join link.", 404)
    store.run("UPDATE join_links SET revoked = 1 WHERE id = ?", link_id)


def _usable(store: Store, token: str):
    if not token or not token.startswith(JOIN_PREFIX):
        return None
    return store.one("SELECT * FROM join_links WHERE token_hash = ? AND revoked = 0 AND used_by IS NULL "
                     "AND expires > ?", _hash(token), iso())


def check_link(store: Store, token: str) -> dict:
    """What the sign-up page shows for a join link, before the person picks a name."""
    r = _usable(store, token)
    if not r or mode(store) == "closed":
        return {"valid": False}
    inviter = store.one("SELECT name FROM users WHERE id = ?", r["user_id"])
    return {"valid": True, "from": inviter["name"] if inviter else None}


# --- signing up -------------------------------------------------------------------------------------

def sign_up(store: Store, name: str, password: str, join: str | None = None) -> dict:
    """Create a member's account. In `invite` mode a join link is needed (and used up); in `open` mode one is
    used up if given, so it can't be passed on."""
    if not store.one("SELECT 1 FROM users"):
        raise AccessError("Nobody has set up this Bounty yet: the first account is made with setup.", 409)
    m = mode(store)
    if m == "closed":
        raise AccessError("Sign-up is closed on this server. Ask the admin to add you.", 403)
    link = _usable(store, join) if join else None
    if join and not link:
        raise AccessError("That join link has been used, has expired or was revoked. Ask for a new one.", 403)
    if m == "invite" and not link:
        raise AccessError("You need a join link from a member to sign up here.", 403)
    with store.tx():
        user = create_user(store, name, "member", password)
        if link and not store.run("UPDATE join_links SET used_by = ?, used = ? WHERE id = ? AND used_by IS NULL",
                                  user["id"], iso(), link["id"]).rowcount:
            raise AccessError("That join link was just used by someone else. Ask for a new one.", 409)
    return user
