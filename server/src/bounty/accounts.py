"""Account upkeep: passwords, sign-ins, closing and reopening accounts, the admin role, names, and getting your own
data back from a backup.

**Passwords.** A member changes their own (with the current one); every other sign-in of theirs ends. A member who
forgot theirs gets a reset link (a bty_reset_ token, single use, RESET_HOURS) from the admin; the admin who forgot
theirs makes one on the server itself (`bounty recover NAME`, which opens the database directly: having the server's
files is the proof). Using a link sets the password and ends every sign-in. A reset token reaches only
/api/password/reset.

**Sign-ins** (sessions): each member lists theirs (what signed in, when, when last used) and ends any of them, or
all but this one. Unused for auth.SESSION_IDLE_DAYS, a session ends by itself.

**Closing an account** keeps everything (the ledger is append-only), but the person can't sign in, their paired
apps stop working, the scheduler charges no penalties and sends nothing, and they drop out of other people's lives
here: partners on both sides are let go (and told), they leave every shared project and their own are unshared,
their open board posts, pending offers, join links and reset links end. The admin closes and reopens any member's
account; a member closes their own (with their password). Reopening doesn't charge for what fell due while it was
closed. An account with no data of its own can be deleted outright (members.erase).

**The admin role** moves to another member when the admin hands it over (with their password). There is always
exactly one admin, and the admin's account can't be closed or deleted while they hold the role.
"""

import hashlib
import secrets
import shutil
import sqlite3
import tempfile
from datetime import timedelta
from pathlib import Path

from . import auth, backup, members, notify
from .db import Store, iso, now
from .members import AccessError

RESET_PREFIX = "bty_reset_"
RESET_HOURS = 24


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _row(store: Store, user_id: int):
    r = members.get_user(store, user_id)
    if not r:
        raise AccessError("No such member.", 404)
    return r


def _check_password(store: Store, user: dict, password: str) -> None:
    r = _row(store, user["id"])
    if not auth.check_password(password or "", r["pw_hash"]):
        raise AccessError("That isn't your current password.", 403)


# --- passwords --------------------------------------------------------------------------------------

def set_password(store: Store, user_id: int, password: str, keep: str | None = None) -> None:
    """Set a password and end every session but `keep` (a token hash)."""
    auth.check_new_password(password)
    with store.tx():
        store.run("UPDATE users SET pw_hash = ? WHERE id = ?", auth.hash_password(password), user_id)
        store.run("DELETE FROM sessions WHERE user_id = ? AND token_hash IS NOT ?", user_id, keep)


def change_password(store: Store, user: dict, current: str, new: str, keep: str | None) -> dict:
    _check_password(store, user, current)
    set_password(store, user["id"], new, keep)
    notify.send(store, user["id"], "Your Bounty password was changed", "Your other sign-ins were ended.",
                "/#settings/account")
    return {"ok": True, "sessions": sessions(store, user, keep)}


def create_reset(store: Store, admin: dict | None, who) -> dict:
    """A reset link for `who`, from the admin (or from the server's own files: admin None). Earlier unused links for
    them stop working."""
    if admin is not None and admin["role"] != "admin":
        raise AccessError("Only the admin makes password reset links.")
    m = members.find(store, who)
    if m["disabled"]:
        raise AccessError(f"{m['name']}'s account is closed. Reopen it first.", 409)
    token = RESET_PREFIX + secrets.token_urlsafe(24)
    stamp = now()
    with store.tx():
        store.run("UPDATE reset_links SET expires = ? WHERE user_id = ? AND used IS NULL AND expires > ?",
                  iso(stamp), m["id"], iso(stamp))
        cur = store.run("INSERT INTO reset_links (user_id, made_by, token_hash, created, expires) VALUES (?, ?, ?, ?, ?)",
                        m["id"], admin["id"] if admin else None, _hash(token), iso(stamp),
                        iso(stamp + timedelta(hours=RESET_HOURS)))
    return {"id": cur.lastrowid, "member": members.brief(m), "token": token, "path": f"/#reset={token}",
            "expires": iso(stamp + timedelta(hours=RESET_HOURS))}


def _usable_reset(store: Store, token: str | None):
    if not token or not token.startswith(RESET_PREFIX):
        return None
    return store.one("SELECT r.*, u.name, u.disabled FROM reset_links r JOIN users u ON u.id = r.user_id"
                     " WHERE r.token_hash = ? AND r.used IS NULL AND r.expires > ?", _hash(token), iso())


def check_reset(store: Store, token: str) -> dict:
    r = _usable_reset(store, token)
    if not r or r["disabled"]:
        return {"valid": False}
    return {"valid": True, "name": r["name"]}


def use_reset(store: Store, token: str, password: str) -> dict:
    """Set the password a reset link is for. Returns the user (the caller signs them in)."""
    r = _usable_reset(store, token)
    if not r or r["disabled"]:
        raise AccessError("That reset link has been used or has expired. Ask the admin for a new one.", 403)
    auth.check_new_password(password)
    with store.tx():
        if not store.run("UPDATE reset_links SET used = ? WHERE id = ? AND used IS NULL", iso(), r["id"]).rowcount:
            raise AccessError("That reset link has just been used.", 409)
        set_password(store, r["user_id"], password)
    return auth.user_dict(_row(store, r["user_id"]))


# --- sessions ---------------------------------------------------------------------------------------

def sessions(store: Store, user: dict, current: str | None = None) -> list[dict]:
    """Your sign-ins, the most recently used first. `current`: the token hash of this request's session."""
    return [{"id": r["rowid"], "label": r["label"] or "", "agent": r["agent"] or "", "created": r["created"],
             "lastUsed": r["last_used"] or r["created"], "current": r["token_hash"] == current}
            for r in store.all("SELECT rowid, * FROM sessions WHERE user_id = ? ORDER BY COALESCE(last_used, created)"
                               " DESC", user["id"])]


def end_session(store: Store, user: dict, session_id: int) -> None:
    if not store.run("DELETE FROM sessions WHERE rowid = ? AND user_id = ?", session_id, user["id"]).rowcount:
        raise AccessError("No such sign-in.", 404)


def end_other_sessions(store: Store, user: dict, current: str | None) -> int:
    return store.run("DELETE FROM sessions WHERE user_id = ? AND token_hash IS NOT ?", user["id"], current).rowcount


# --- names ------------------------------------------------------------------------------------------

def rename(store: Store, user: dict, name: str) -> dict:
    """Change your name (you log in with it). Names are unique, ignoring case."""
    name = auth.check_name(store, name, user["id"])
    store.run("UPDATE users SET name = ? WHERE id = ?", name, user["id"])
    return auth.user_dict(_row(store, user["id"]))


# --- closing, reopening, deleting -------------------------------------------------------------------

def _let_go(store: Store, r) -> None:
    """Undo a closing member's ties to everyone else (see the module's notes)."""
    from . import sharing
    uid, name, stamp = r["id"], r["name"], iso()
    for p in store.all("SELECT user_id FROM partners WHERE partner_id = ? AND accepted IS NOT NULL", uid):
        notify.send(store, p["user_id"], f"{name} is no longer your accountability partner",
                    "Their account was closed. You can ask someone else in Settings › People.", "/#settings/members")
    mine = store.one("SELECT partner_id, accepted FROM partners WHERE user_id = ?", uid)
    if mine and mine["accepted"]:
        notify.send(store, mine["partner_id"], f"{name}'s account was closed",
                    "You won't hear about their tasks any more.", "/#partner")
    store.run("DELETE FROM partners WHERE user_id = ? OR partner_id = ?", uid, uid)
    for p in store.all("SELECT project_id FROM project_members WHERE user_id = ?", uid):
        sharing.leave(store, p["project_id"], uid)
    for p in store.all("SELECT m.project_id, m.user_id, p.name FROM project_members m JOIN projects p"
                       " ON p.id = m.project_id WHERE p.user_id = ?", uid):
        sharing.leave(store, p["project_id"], p["user_id"])
        notify.send(store, p["user_id"], f"{p['name']} isn't shared any more",
                    f"{name}'s account was closed. Your tasks from it are still yours, with no project.", "/#browse")
    store.run("UPDATE posts SET status = 'withdrawn', decided_at = ? WHERE user_id = ? AND status = 'open'", stamp, uid)
    store.run("UPDATE offers SET status = 'withdrawn', decided_at = ? WHERE from_user_id = ? AND status = 'pending'",
              stamp, uid)
    store.run("UPDATE offers SET status = 'declined', decline_note = 'Their account was closed.', decided_at = ?"
              " WHERE user_id = ? AND status = 'pending'", stamp, uid)
    store.run("UPDATE join_links SET revoked = 1 WHERE user_id = ? AND used_by IS NULL", uid)
    store.run("UPDATE reset_links SET expires = ? WHERE user_id = ? AND used IS NULL AND expires > ?", stamp, uid, stamp)


def close(store: Store, actor: dict, member_id: int, password: str | None = None) -> dict:
    """Close an account: the admin closes anyone's but their own; a member closes their own with their password."""
    r = _row(store, member_id)
    own = member_id == actor["id"]
    if not own and actor["role"] != "admin":
        raise AccessError("Only the admin closes other members' accounts.")
    if r["role"] == "admin":
        raise AccessError("The admin's account can't be closed. Hand the admin role to someone else first.", 409)
    if own:
        _check_password(store, actor, password or "")
    if r["disabled"]:
        return member_view(store, member_id)
    with store.tx():
        store.run("UPDATE users SET disabled = ? WHERE id = ?", iso(), member_id)
        store.run("DELETE FROM sessions WHERE user_id = ?", member_id)
    _let_go(store, r)
    if own:
        admin = store.one("SELECT id FROM users WHERE role = 'admin'")
        if admin:
            notify.send(store, admin["id"], f"{r['name']} closed their account",
                        "Their data is kept. You can reopen it in Settings › People.", "/#settings/members")
    return member_view(store, member_id)


def reopen(store: Store, admin: dict, member_id: int) -> dict:
    """Reopen a closed account. Tasks that fell due while it was closed are not charged."""
    if admin["role"] != "admin":
        raise AccessError("Only the admin reopens accounts.")
    r = _row(store, member_id)
    if not r["disabled"]:
        return member_view(store, member_id)
    from . import tasks
    with store.tx():
        for t in store.all("SELECT * FROM tasks WHERE user_id = ? AND status = 'open' AND penalized = 0 AND due < ?",
                           member_id, iso()):
            store.run("UPDATE tasks SET penalized = 1 WHERE id = ?", t["id"])
            tasks.spawn_next(store, t)
        store.run("UPDATE users SET disabled = NULL WHERE id = ?", member_id)
    notify.send(store, member_id, "Your Bounty account is open again", "Nothing that fell due meanwhile was charged.",
                "/")
    return member_view(store, member_id)


def delete_own(store: Store, user: dict, password: str) -> None:
    """Delete your own account, if it has no data of its own (else close it)."""
    _check_password(store, user, password)
    members.erase(store, _row(store, user["id"]))


def member_view(store: Store, member_id: int) -> dict:
    r = _row(store, member_id)
    return {**members.brief(r), "role": r["role"], "disabled": r["disabled"]}


# --- the admin role ---------------------------------------------------------------------------------

def hand_over(store: Store, admin: dict, who, password: str) -> dict:
    """Make another member the admin. You become a member."""
    if admin["role"] != "admin":
        raise AccessError("Only the admin hands over the admin role.")
    _check_password(store, admin, password)
    m = members.find(store, who)
    if m["id"] == admin["id"]:
        raise AccessError("You're the admin already.", 400)
    if m["disabled"]:
        raise AccessError(f"{m['name']}'s account is closed. Reopen it first.", 409)
    with store.tx():
        store.run("UPDATE users SET role = 'member' WHERE id = ?", admin["id"])
        store.run("UPDATE users SET role = 'admin' WHERE id = ?", m["id"])
    notify.send(store, m["id"], f"{admin['name']} made you Bounty's admin",
                "You can now add and close members, run backups and change the server's settings.", "/#settings/members")
    return member_view(store, m["id"])


# --- your data from a backup ------------------------------------------------------------------------

def my_backups(store: Store) -> list[dict]:
    """The backups there are (names and dates): any member may get their own data back from one."""
    return [{"name": b["name"], "created": b["created"]} for b in backup.list_backups(store)]


def export_from_backup(store: Store, user: dict, name: str) -> dict:
    """Your data as it was in backup `name`, as a Bounty JSON export (import it to get open tasks and inbox items
    back; what's still here is skipped). Nobody else's data is read."""
    from . import exports
    folder = backup.folder(store)
    if folder is None or not backup.NAME.match(name or "") or not (folder / name).is_file():
        raise AccessError("No such backup.", 404)
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "b.db"
        shutil.copyfile(folder / name, copy)
        old = Store(copy)  # brought up to this version's schema, in the copy only
        try:
            r = old.one("SELECT * FROM users WHERE id = ?", user["id"])
            if not r:
                raise AccessError("You had no account yet when that backup was made.", 404)
            doc = exports.export_json(old, auth.user_dict(r))
        except sqlite3.DatabaseError:
            raise AccessError("That backup can't be read.", 409) from None
        finally:
            old.conn.close()
    doc["fromBackup"] = name
    return doc
