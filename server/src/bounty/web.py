"""The HTTP side of being fast: JSON sent without a second pass, ETags, the static files, live changes.

    fast(data)           JSON straight from plain dicts. Returning a dict from a route makes FastAPI walk and copy
                         every value first (`jsonable_encoder`), which costs more than the SQL on a long list.
    answer(...)          `fast`, plus an ETag known before any work: the same member, revision, minute and URL give the
                         same answer, so a poll that finds nothing new is a 304 with no query behind it.
    Etags                middleware: every other GET /api/* answer gets an ETag from its content.
    Static               the web app's files, gzipped once and kept; `sw.js` gets a cache name from their content.
    changes(...)         GET /api/events: "something changed", as server-sent events.
"""

import asyncio
import gzip
import hashlib
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .db import BOOT, Store, now

JSON_TYPE = "application/json"


def fast(data) -> Response:
    """`data` must already be plain JSON values (what the modules' `to_dict` functions give)."""
    return JSONResponse(data)


# --- ETags ------------------------------------------------------------------------------------------------------

def _early(store: Store, user_id: int, request: Request) -> str:
    # The minute is in it because answers depend on the clock too: overdue, today, the allowance.
    key = f"{BOOT}|{store.revision}|{user_id}|{int(now().timestamp()) // 60}|{request.url.path}?{request.url.query}"
    return 'W/"' + hashlib.blake2b(key.encode(), digest_size=12).hexdigest() + '"'


def answer(request: Request, store: Store, user_id: int, make: Callable[[], object]) -> Response:
    """The answer to a read of `user_id`'s data that depends only on the database, the clock and the URL. Call it once
    the caller is known and allowed (it's keyed by member, but it checks nothing)."""
    tag = _early(store, user_id, request)
    if tag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers={"etag": tag, "cache-control": "no-cache"})
    resp = fast(make())
    if _early(store, user_id, request) == tag:  # else something was written meanwhile: Etags tags the content
        resp.headers["etag"] = tag
        resp.headers["cache-control"] = "no-cache"
    return resp


class Etags:
    """Answers to GET /api/* carry an ETag; a client that sends it back gets 304 and no body. Phones on cellular and
    the poller then pay only for what changed. Anything but a 200 in JSON passes straight through."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "GET" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        start, chunks = None, []

        async def tagged(message):
            nonlocal start
            if message["type"] == "http.response.start":
                h = {k.lower(): v for k, v in message["headers"]}
                if message["status"] == 200 and h.get(b"content-type") == JSON_TYPE.encode() and b"etag" not in h:
                    start = message  # held back until the whole body is known
                    return
            elif start is not None and message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if message.get("more_body"):
                    return
                body = b"".join(chunks)
                tag = b'"' + hashlib.blake2b(body, digest_size=12).hexdigest().encode() + b'"'
                sent = next((v for k, v in scope["headers"] if k == b"if-none-match"), b"")
                keep = [(k, v) for k, v in start["headers"] if k.lower() not in (b"content-length", b"cache-control")]
                own = [(b"etag", tag), (b"cache-control", b"no-cache")]
                if tag in sent:
                    await send({"type": "http.response.start", "status": 304, "headers": own})
                    return await send({"type": "http.response.body", "body": b""})
                await send({**start, "headers": [*keep, *own, (b"content-length", str(len(body)).encode())]})
                return await send({"type": "http.response.body", "body": body})
            await send(message)

        await self.app(scope, receive, tagged)


# --- the web app's files ----------------------------------------------------------------------------------------

TEXT = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml",
        ".json": "application/json", ".webmanifest": "application/manifest+json"}
VERSION = b"__VERSION__"  # in sw.js


class Static(StaticFiles):
    """The web app's files. There is no build step to put hashes in file names, so every file is revalidated
    (a 304 costs a few bytes on the LAN). The service worker keeps the shell and answers from it; its cache is named
    after the files' content, so any change to any of them makes a new worker, a new cache and a whole new shell,
    never a mix of old and new modules. Text files are gzipped once, at the best level, not on every request."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.kept: dict[str, tuple] = {}  # path -> (mtime, size, version, etag, plain, gzipped)

    def version(self) -> str:
        """A hash of every file's name and content."""
        h = hashlib.blake2b(digest_size=8)
        for p in sorted(Path(self.directory).rglob("*")):
            if p.is_file() and not p.name.startswith("."):
                h.update(p.relative_to(self.directory).as_posix().encode() + b"\0")
                h.update(hashlib.blake2b(p.read_bytes()).digest())
        return h.hexdigest()

    def _load(self, path: Path, stat) -> tuple:
        version = self.version() if path.name == "sw.js" else ""
        have = self.kept.get(str(path))
        if have and have[:3] == (stat.st_mtime_ns, stat.st_size, version):
            return have
        body = path.read_bytes()
        if version:
            body = body.replace(VERSION, version.encode())
        tag = hashlib.blake2b(body, digest_size=12).hexdigest()
        have = (stat.st_mtime_ns, stat.st_size, version, tag, body, gzip.compress(body, 9, mtime=0))
        self.kept[str(path)] = have
        return have

    def file_response(self, full_path, stat_result, scope, status_code: int = 200) -> Response:
        path = Path(full_path)
        kind = TEXT.get(path.suffix)
        if kind is None:
            resp = super().file_response(full_path, stat_result, scope, status_code)
            resp.headers["cache-control"] = "no-cache"
            return resp
        req = {k: v for k, v in scope["headers"]}
        *_, tag, plain, packed = self._load(path, stat_result)
        zipped = b"gzip" in req.get(b"accept-encoding", b"")
        etag = f'"{tag}{"-gz" if zipped else ""}"'
        headers = {"etag": etag, "cache-control": "no-cache", "vary": "Accept-Encoding"}
        if status_code == 200 and tag.encode() in req.get(b"if-none-match", b""):
            return Response(status_code=304, headers=headers)
        if zipped:
            headers["content-encoding"] = "gzip"
        return Response(packed if zipped else plain, status_code, headers, kind)


# --- live changes -----------------------------------------------------------------------------------------------

CHECK, KEEPALIVE, LIFETIME = 0.4, 20.0, 600.0  # seconds


async def changes(store: Store, still_in: Callable[[], bool], check: float = CHECK, keepalive: float = KEEPALIVE,
                  lifetime: float = LIFETIME) -> AsyncIterator[str]:
    """Server-sent events: `data: <revision>` now and each time the revision moves. It says that something changed,
    never what or whose; the client then asks /api/sync, which checks who it is. One integer is compared per `check`
    and nothing is locked. The stream ends after `lifetime` (the browser reconnects), or once the sign-in ends."""
    loop = asyncio.get_running_loop()
    begun = beat = loop.time()
    last = None
    yield "retry: 5000\n\n"
    while loop.time() - begun < lifetime:
        rev = store.conn.total_changes  # no lock: a reader must never make the event loop wait for a writer
        if rev != last:
            last, beat = rev, loop.time()
            yield f"data: {BOOT}.{rev}\n\n"
        elif loop.time() - beat >= keepalive:
            beat = loop.time()
            if not await asyncio.to_thread(still_in):
                return
            yield ": still here\n\n"
        await asyncio.sleep(check)
