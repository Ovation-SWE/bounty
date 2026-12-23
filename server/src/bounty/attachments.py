"""Files attached to a task (or to one of its comments).

Where: `$BOUNTY_FILES_DIR`, else `files/` next to the database (`<data>/files`). One folder per Bounty server.
A file is stored once per content, as `<sha256[:2]>/<sha256>`: the name it was uploaded with is only shown, never
used for a path. Several rows may share one file; deleting the last row deletes the file (`sweep`), and so does
deleting the task or the comment it was on. The SQLite backups do not include this folder: back it up yourself.

Upload: the request body is the file itself (no multipart), streamed to a temporary file in 64 KB chunks while
its SHA-256 is computed, so a large file never sits in memory. The cap is the server setting `attachmentMaxMB`
(default 100, the admin's to change); a bigger upload is refused with 413 as soon as it passes the cap.

Download: only over /api/* with a member's session or user token, and only for someone who can see the task
(its member). It is always sent as a download (`Content-Disposition: attachment`) with
`nosniff` and a sandboxing CSP, and with a harmless Content-Type, so an uploaded HTML or SVG file can't run in
the app's origin.
"""

import asyncio
import hashlib
import mimetypes
import os
import re
import tempfile
import time
import unicodedata
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import quote

from . import activity, members, tasks
from .db import Store, iso

SETTING = "attachmentMaxMB"
DEFAULT_MAX_MB = 100
CHUNK = 64 * 1024
WRITE = 1024 * 1024  # an upload is hashed and written this much at a time, off the event loop
MAX_NAME = 200
SHARD = re.compile(r"^[0-9a-f]{2}$")
SHA = re.compile(r"^[0-9a-f]{64}$")
MIME = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,127}$")
# Served with their own type (an <img> can show them; none of them runs script). Anything else: octet-stream.
SAFE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf", "text/plain"}


class AttachmentError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- where and how big ---------------------------------------------------------------------------------

def folder(store: Store) -> Path | None:
    env = os.environ.get("BOUNTY_FILES_DIR")
    if env:
        return Path(env)
    if store.path == ":memory:" or store.path.startswith("file:"):
        return None
    return Path(store.path).parent / "files"


def max_mb(store: Store) -> int:
    v = store.setting(SETTING)
    return v if isinstance(v, int) and v > 0 else DEFAULT_MAX_MB


def limits(store: Store) -> dict:
    return {"maxMB": max_mb(store), "maxBytes": max_mb(store) * 1024 * 1024}


def set_limit(store: Store, user: dict, mb) -> dict:
    if user["role"] != "admin":
        raise AttachmentError("Only the admin changes the upload limit.", 403)
    if mb is not None and (not isinstance(mb, int) or isinstance(mb, bool) or not 1 <= mb <= 10240):
        raise AttachmentError("maxMB must be a whole number from 1 to 10240.")
    store.set_setting(SETTING, mb)
    return limits(store)


# --- names and types -----------------------------------------------------------------------------------

def clean_name(name) -> str:
    """The name to show. Only the last path segment survives; control characters and quotes go."""
    name = unicodedata.normalize("NFC", str(name or "")).replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '"').strip()
    if name in ("", ".", ".."):
        name = "file"
    return name[:MAX_NAME]


def clean_mime(mime, name: str) -> str:
    m = str(mime or "").split(";")[0].strip().lower()
    if not MIME.match(m) or m == "application/octet-stream":
        m = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return m


def to_dict(r) -> dict:
    return {"id": r["id"], "taskId": r["task_id"], "commentId": r["comment_id"], "userId": r["user_id"],
            "authorId": r["author_id"], "author": r["author"], "name": r["name"], "mime": r["mime"],
            "size": r["size"], "sha256": r["sha256"], "created": r["created"], "url": f"/api/attachments/{r['id']}"}


SELECT = "SELECT a.*, u.name AS author FROM attachments a LEFT JOIN users u ON u.id = a.author_id"


def _get(store: Store, att_id: int):
    return store.one(f"{SELECT} WHERE a.id = ?", att_id)


def visible(store: Store, viewer: dict, att_id: int):
    r = _get(store, att_id)
    if not r or not members.can_view(store, viewer, r["user_id"]):
        raise AttachmentError(f"No attachment #{att_id}.", 404)
    return r


def list_for_task(store: Store, viewer: dict, task_id: int, _checked=None) -> list[dict]:
    t = _checked or tasks.visible(store, viewer, task_id)
    return [to_dict(r) for r in store.all(f"{SELECT} WHERE a.task_id = ? AND a.user_id = ? ORDER BY a.id",
                                          task_id, t["user_id"])]


# --- upload --------------------------------------------------------------------------------------------

async def receive(store: Store, user: dict, task_id: int, name, mime, chunks: AsyncIterator[bytes],
                  length: int | None = None, comment_id: int | None = None) -> dict:
    """Stream an upload to disk and attach it to the task (and comment). Anyone who can see the task may."""
    def begin():  # this runs on the event loop: what waits for the store or the disk goes to a thread
        t = tasks.visible(store, user, task_id)
        if comment_id is not None:
            c = store.one("SELECT task_id FROM comments WHERE id = ?", comment_id)
            if not c or c["task_id"] != task_id:
                raise AttachmentError(f"No comment #{comment_id} on task #{task_id}.", 404)
        return t, limits(store)["maxBytes"]

    t, cap = await asyncio.to_thread(begin)
    if length is not None and length > cap:
        raise AttachmentError(f"That file is too big (the limit is {max_mb(store)} MB).", 413)
    d = folder(store)
    if d is None:
        raise AttachmentError("This server has nowhere to keep files.", 409)
    name = clean_name(name)
    mime = clean_mime(mime, name)
    (d / "tmp").mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=d / "tmp", suffix=".part")
    tmp = Path(tmp_name)
    digest, size = hashlib.sha256(), 0
    pending, held = [], 0

    def put(f, parts: list[bytes]) -> None:
        for p in parts:
            digest.update(p)
            f.write(p)

    def finish(sha: str, rel: str) -> int:
        with store.tx():  # under the store's lock: `sweep` never sees the file without its row
            tasks.visible(store, user, task_id)  # still there?
            dest = d / rel
            dest.parent.mkdir(exist_ok=True)
            if not dest.exists():
                os.replace(tmp, dest)
            cur = store.run("INSERT INTO attachments (user_id, task_id, comment_id, author_id, name, mime, size, sha256,"
                            " path, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            t["user_id"], task_id, comment_id, user["id"], name, mime, size, sha, rel, iso())
            activity.record(store, t["user_id"], user["id"], "attached", task_id, attachmentId=cur.lastrowid, name=name)
        return cur.lastrowid

    try:
        with os.fdopen(fd, "wb") as f:
            async for chunk in chunks:
                size += len(chunk)
                if size > cap:
                    raise AttachmentError(f"That file is too big (the limit is {max_mb(store)} MB).", 413)
                pending.append(chunk)
                held += len(chunk)
                if held >= WRITE:
                    await asyncio.to_thread(put, f, pending)
                    pending, held = [], 0
            await asyncio.to_thread(put, f, pending)
        if size == 0:
            raise AttachmentError("That file is empty.")
        sha = digest.hexdigest()
        row = await asyncio.to_thread(finish, sha, f"{sha[:2]}/{sha}")
    finally:
        tmp.unlink(missing_ok=True)
    return to_dict(_get(store, row))


# --- download and delete -------------------------------------------------------------------------------

def file_for(store: Store, viewer: dict, att_id: int) -> tuple[Path, dict]:
    r = visible(store, viewer, att_id)
    d = folder(store)
    p = d / r["path"] if d else None
    if p is None or not SHA.match(p.name) or not p.is_file():
        raise AttachmentError("That file is missing from the server's files folder.", 410)
    return p, to_dict(r)


def download_headers(a: dict) -> dict:
    ascii_name = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\;' else "_" for ch in a["name"]) or "file"
    return {
        "content-disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(a['name'], safe='')}",
        "x-content-type-options": "nosniff",
        "content-security-policy": "default-src 'none'; sandbox",
        "cache-control": "private, no-cache",
        "content-encoding": "identity",  # never gzip a file on the NAS's CPU
    }


def media_type(a: dict) -> str:
    return a["mime"] if a["mime"] in SAFE_TYPES else "application/octet-stream"


def delete(store: Store, user: dict, att_id: int) -> dict:
    """The person who attached it removes it (the task's member, if that person's account is gone)."""
    with store.tx():
        r = visible(store, user, att_id)
        mine = r["author_id"] == user["id"] or (r["author_id"] is None and r["user_id"] == user["id"])
        if not mine:
            raise AttachmentError("Only the person who attached a file removes it.", 403)
        store.run("DELETE FROM attachments WHERE id = ?", att_id)
    sweep(store)
    return {"ok": True, "id": att_id, "taskId": r["task_id"]}


def sweep(store: Store, stale_after: float = 86400) -> int:
    """Delete stored files no row refers to any more (and half-finished uploads a day old). Returns how many."""
    d = folder(store)
    if d is None or not d.is_dir():
        return 0
    removed = 0
    with store.lock:
        used = {r["path"] for r in store.all("SELECT DISTINCT path FROM attachments")}
        for sub in d.iterdir():
            if not (sub.is_dir() and SHARD.match(sub.name)):
                continue
            for p in sub.iterdir():
                if SHA.match(p.name) and f"{sub.name}/{p.name}" not in used:
                    p.unlink(missing_ok=True)
                    removed += 1
    tmp = d / "tmp"
    if tmp.is_dir():
        for p in tmp.glob("*.part"):
            try:
                if time.time() - p.stat().st_mtime > stale_after:
                    p.unlink(missing_ok=True)
            except OSError:
                pass
    return removed


def export(store: Store, user_id: int) -> list[dict]:
    """Metadata only: the files themselves are in the files folder, not in an export."""
    return [to_dict(r) for r in store.all(f"{SELECT} WHERE a.user_id = ? ORDER BY a.id", user_id)]
