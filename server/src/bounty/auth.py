"""Users, passwords and tokens.

Every person is a member with their own tasks and wallet; the first account is the admin. Accountability
partners, contacts and who may see what are in members.py.

There are two kinds of bearer token, told apart by prefix:
    bty_usr_...  a person's session (web cookie, CLI): reaches /api/*
    bty_app_...  a paired app: reaches only /api/v1/* (wallet and spend)
Only a token's sha256 is stored.
"""

import base64
import hashlib
import hmac
import secrets

from .db import Store, iso

USER_PREFIX = "bty_usr_"
APP_PREFIX = "bty_app_"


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


def create_user(store: Store, name: str, role: str, password: str) -> dict:
    """A member's account. The first account is the admin (`setup`); there is only ever one admin."""
    if role not in ("admin", "member"):
        raise ValueError("role must be admin or member")
    if len(password) < 8:
        raise ValueError("Use a password of at least 8 characters.")
    name = name.strip()
    if not name:
        raise ValueError("A user needs a name.")
    if store.one("SELECT 1 FROM users WHERE name = ?", name):
        raise ValueError(f"There's already a user called {name}.")
    if role == "admin" and store.one("SELECT 1 FROM users WHERE role = 'admin'"):
        raise ValueError("Bounty already has an admin.")
    cur = store.run("INSERT INTO users (name, role, pw_hash, created) VALUES (?, ?, ?, ?)",
                    name, role, hash_password(password), iso())
    return {"id": cur.lastrowid, "name": name, "role": role}


def login(store: Store, name: str, password: str, label: str = "") -> tuple[str, dict] | None:
    row = store.one("SELECT * FROM users WHERE name = ?", name.strip())
    if not row or not check_password(password, row["pw_hash"]):
        return None
    token = new_token(USER_PREFIX)
    store.run("INSERT INTO sessions (token_hash, user_id, label, created) VALUES (?, ?, ?, ?)",
              token_hash(token), row["id"], label[:100], iso())
    return token, user_dict(row)


def logout(store: Store, token: str) -> None:
    store.run("DELETE FROM sessions WHERE token_hash = ?", token_hash(token))


def user_for(store: Store, token: str | None) -> dict | None:
    if not token or not token.startswith(USER_PREFIX):
        return None
    row = store.one("SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
                    token_hash(token))
    return user_dict(row) if row else None
