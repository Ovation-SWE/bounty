"""Users, passwords and tokens.

Every person is a member with their own tasks and wallet; the first account is the admin. Accountability
partners, contacts and who may see what are in members.py.

There are two kinds of bearer token, told apart by prefix:
    bty_usr_...  a person's session (web cookie, CLI): reaches /api/*
    bty_app_...  a paired app: reaches only /api/v1/* (wallet and spend)
Only a token's sha256 is stored.

A session lasts until it is signed out, or goes SESSION_IDLE_DAYS without being used (accounts.py lists and ends
them). A closed account (`users.disabled`) can't sign in, and its sessions stop working.
"""

import base64
import hashlib
import hmac
import secrets

from datetime import timedelta

from .db import Store, iso, now, parse_time

USER_PREFIX = "bty_usr_"
APP_PREFIX = "bty_app_"
SESSION_IDLE_DAYS = 90  # a session unused this long is signed out
TOUCH_EVERY = timedelta(hours=1)  # how often `last_used` is written (not on every request)


class ClosedAccount(ValueError):
    status = 403


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def check_password(password: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2**14, r=8, p=1, dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, base64.b64decode(dk))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def user_dict(row) -> dict:
    return {"id": row["id"], "name": row["name"], "role": row["role"]}


def check_new_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Use a password of at least 8 characters.")
    if len(password) > 1024:
        raise ValueError("That password is too long.")


def check_name(store: Store, name: str, user_id: int | None = None) -> str:
    """A usable, free name (names are unique ignoring case: `users.name` is COLLATE NOCASE)."""
    name = " ".join(str(name or "").split())
    if not name:
        raise ValueError("A user needs a name.")
    if len(name) > 60:
        raise ValueError("Use a name of 60 characters or fewer.")
    if store.one("SELECT 1 FROM users WHERE name = ? AND id IS NOT ?", name, user_id):
        raise ValueError(f"There's already a user called {name}.")
    return name


def create_user(store: Store, name: str, role: str, password: str) -> dict:
    """A member's account. The first account is the admin (`setup`); there is only ever one admin."""
    if role not in ("admin", "member"):
        raise ValueError("role must be admin or member")
    check_new_password(password)
    name = check_name(store, name)
    if role == "admin" and store.one("SELECT 1 FROM users WHERE role = 'admin'"):
        raise ValueError("Bounty already has an admin.")
    cur = store.run("INSERT INTO users (name, role, pw_hash, created) VALUES (?, ?, ?, ?)",
                    name, role, hash_password(password), iso())
    return {"id": cur.lastrowid, "name": name, "role": role}


def start_session(store: Store, user_id: int, label: str = "", agent: str = "") -> str:
    token = new_token(USER_PREFIX)
    stamp = iso()
    store.run("INSERT INTO sessions (token_hash, user_id, label, created, last_used, agent) VALUES (?, ?, ?, ?, ?, ?)",
              token_hash(token), user_id, (label or "")[:100], stamp, stamp, (agent or "")[:200])
    return token


def login(store: Store, name: str, password: str, label: str = "", agent: str = "") -> tuple[str, dict] | None:
    """A new session, or None for a wrong name or password. A closed account raises ClosedAccount (only once the
    password is right, so it says nothing about names)."""
    row = store.one("SELECT * FROM users WHERE name = ?", " ".join(name.split()))
    if not row or not check_password(password, row["pw_hash"]):
        return None
    if row["disabled"]:
        raise ClosedAccount("This account is closed. Ask the admin to reopen it.")
    return start_session(store, row["id"], label, agent), user_dict(row)


def logout(store: Store, token: str) -> None:
    store.run("DELETE FROM sessions WHERE token_hash = ?", token_hash(token))


def user_for(store: Store, token: str | None) -> dict | None:
    if not token or not token.startswith(USER_PREFIX):
        return None
    th = token_hash(token)
    row = store.one("SELECT u.*, s.last_used FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
                    th)
    if not row or row["disabled"]:
        return None
    t = now()
    try:
        last = parse_time(row["last_used"]) if row["last_used"] else None
    except ValueError:
        last = None
    if last is not None and t - last > timedelta(days=SESSION_IDLE_DAYS):
        store.run("DELETE FROM sessions WHERE token_hash = ?", th)
        return None
    if last is None or t - last > TOUCH_EVERY:
        store.run("UPDATE sessions SET last_used = ? WHERE token_hash = ?", iso(t), th)
    return user_dict(row)
