"""An ICS calendar feed of open tasks, for calendars that subscribe to a URL (Proton, Google, Apple).

Those calendars are fetched by the provider's servers, so the feed has to be reachable from the internet
while the rest of Bounty stays private. It is therefore served by its own tiny ASGI app on its own port
(`create_calendar_app`), which answers only `GET /cal/<token>.ics` and `/healthz`. The main app never
serves /cal/.

Feeds:
    token     bty_cal_ + 256 random bits. Shown once; only its sha256 is stored. Revoke or regenerate it.
              It reaches only the feed; no other token reaches the feed.
    privacy   busy   every event is "Busy"
              title  the task's title only (default)
              full   title, notes, points, penalty, project and tags

Each open task with a scheduled or due time is one VEVENT: UID task-<id>@bounty, at its scheduled time if it
has one (else its due time), lasting its duration (else 30 minutes). A task at 23:59, the "no time" default,
is an all-day event. Finished or deleted tasks drop out.
"""

import asyncio
import ipaddress
import json
import re
import secrets
import time as _time
from datetime import UTC, datetime, timedelta

from starlette.responses import Response

from . import auth, recur
from .access import owner_id
from .db import Store, iso, now as utcnow, parse_time, points
from .tasks import TaskError

PREFIX = "bty_cal_"
PRIVACY = ("busy", "title", "full")
DEFAULT_MINUTES = 30
MAX_EVENTS = 2000
FEED_PATH = re.compile(r"^/cal/(" + PREFIX + r"[A-Za-z0-9_-]{20,100})\.ics$")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


# --- feeds -----------------------------------------------------------------------------------------

def to_dict(r) -> dict:
    return {"id": r["id"], "privacy": r["privacy"], "created": r["created"], "revoked": bool(r["revoked"])}


def _privacy(p: str | None) -> str:
    p = p or "title"
    if p not in PRIVACY:
        raise TaskError("privacy must be busy, title or full.")
    return p


def _row(store: Store, user: dict, feed_id: int):
    r = store.one("SELECT * FROM cal_feeds WHERE id = ? AND user_id IS ?", feed_id, owner_id(user))
    if not r:
        raise TaskError(f"No calendar feed #{feed_id}.", 404)
    return r


def url_for(store: Store, path: str) -> str | None:
    base = store.setting("calendarUrl")
    return base.rstrip("/") + path if base else None


def create(store: Store, user: dict, privacy: str | None = None) -> dict:
    """A new feed. The result carries the token and its URL: they are shown only now."""
    token = PREFIX + secrets.token_urlsafe(32)  # 256 bits
    cur = store.run("INSERT INTO cal_feeds (user_id, token_hash, privacy, created) VALUES (?, ?, ?, ?)",
                    owner_id(user), auth.token_hash(token), _privacy(privacy), iso())
    path = f"/cal/{token}.ics"
    return {**to_dict(_row(store, user, cur.lastrowid)), "token": token, "path": path, "url": url_for(store, path)}


def list_feeds(store: Store, user: dict, include_revoked: bool = False) -> list[dict]:
    sql = "SELECT * FROM cal_feeds WHERE user_id IS ?" + ("" if include_revoked else " AND revoked = 0") + " ORDER BY id"
    return [to_dict(r) for r in store.all(sql, owner_id(user))]


def set_privacy(store: Store, user: dict, feed_id: int, privacy: str) -> dict:
    r = _row(store, user, feed_id)
    if r["revoked"]:
        raise TaskError("This feed was revoked.", 409)
    store.run("UPDATE cal_feeds SET privacy = ? WHERE id = ?", _privacy(privacy), feed_id)
    return to_dict(_row(store, user, feed_id))


def revoke(store: Store, user: dict, feed_id: int) -> dict:
    _row(store, user, feed_id)
    store.run("UPDATE cal_feeds SET revoked = 1 WHERE id = ?", feed_id)
    return to_dict(_row(store, user, feed_id))


def regenerate(store: Store, user: dict, feed_id: int) -> dict:
    """Revoke a feed's link and make a new one with the same privacy."""
    with store.tx():
        r = _row(store, user, feed_id)
        revoke(store, user, feed_id)
        return create(store, user, r["privacy"])


def feed_for(store: Store, token: str | None):
    if not token or not token.startswith(PREFIX):
        return None
    return store.one("SELECT * FROM cal_feeds WHERE token_hash = ? AND revoked = 0", auth.token_hash(token))


# --- iCalendar ----------------------------------------------------------------------------------------

def escape(text: str) -> str:
    """RFC 5545 TEXT: backslash, semicolon, comma and newlines escaped; control characters dropped."""
    text = CONTROL.sub("", str(text).replace("\r\n", "\n").replace("\r", "\n"))
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold(line: str) -> str:
    """Fold a content line at 75 octets (RFC 5545 3.1), never inside a UTF-8 character."""
    data = line.encode()
    if len(data) <= 75:
        return line
    parts, start, limit = [], 0, 75
    while start < len(data):
        end = min(start + limit, len(data))
        while end < len(data) and (data[end] & 0xC0) == 0x80:  # back off a continuation byte
            end -= 1
        parts.append(data[start:end].decode())
        start, limit = end, 74  # continuation lines begin with a space
    return "\r\n ".join(parts)


def _utc(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _tasks_for(store: Store, user_id: int | None) -> list:
    cols = {r[1] for r in store.all("PRAGMA table_info(tasks)")}
    when = "COALESCE(scheduled_at, due)" if "scheduled_at" in cols else "due"
    return store.all(f"SELECT *, {when} AS cal_at FROM tasks WHERE user_id IS ? AND status = 'open'"
                     f" AND {when} IS NOT NULL ORDER BY {when}, id LIMIT {MAX_EVENTS}", user_id)


def _event(r, privacy: str, tz, stamp: str) -> list[str]:
    start = parse_time(r["cal_at"])
    keys = r.keys()
    lines = ["BEGIN:VEVENT", f"UID:task-{r['id']}@bounty", f"DTSTAMP:{stamp}"]
    local = start.astimezone(tz) if tz else start
    if (local.hour, local.minute) == (23, 59):
        day = local.date()
        lines += [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
    else:
        minutes = r["duration_min"] if "duration_min" in keys and r["duration_min"] else DEFAULT_MINUTES
        lines += [f"DTSTART:{_utc(start)}", f"DURATION:PT{int(minutes)}M"]
    if privacy == "busy":
        lines += ["SUMMARY:Busy", "CLASS:PRIVATE"]
    else:
        lines.append("SUMMARY:" + escape(r["title"]))
    if privacy == "full":
        bits = [r["notes"]] if r["notes"] else []
        money = f"{points(r['points']):g} points"
        if r["penalty"]:
            money += f", {points(r['penalty']):g} penalty if missed"
        bits.append(money)
        if r["project"]:
            bits.append(f"Project: {r['project']}")
        lines.append("DESCRIPTION:" + escape("\n\n".join(bits)))
        cats = ([r["project"]] if r["project"] else []) + json.loads(r["tags"])
        if cats:
            lines.append("CATEGORIES:" + ",".join(escape(c) for c in cats))
    lines += ["TRANSP:OPAQUE", "END:VEVENT"]
    return lines


def render(store: Store, feed, at: datetime | None = None) -> str:
    stamp = _utc(at or utcnow())
    tz = recur.zone(store.user_setting(feed["user_id"], "timezone"))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Bounty//Calendar feed//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "X-WR-CALNAME:Bounty", "REFRESH-INTERVAL;VALUE=DURATION:PT15M", "X-PUBLISHED-TTL:PT15M"]
    for r in _tasks_for(store, feed["user_id"]):
        lines += _event(r, feed["privacy"], tz, stamp)
    lines.append("END:VCALENDAR")
    return "".join(fold(line) + "\r\n" for line in lines)


# --- the calendar listener ----------------------------------------------------------------------------

class TokenBucket:
    """Per-key token buckets: `burst` requests at once, refilled at `rate` per second."""

    def __init__(self, rate: float = 0.5, burst: int = 30, clock=_time.monotonic, max_keys: int = 10000):
        self.rate, self.burst, self.clock, self.max_keys = rate, burst, clock, max_keys
        self.buckets: dict[str, tuple[float, float]] = {}

    def take(self, key: str) -> float:
        """0 when allowed; otherwise how many seconds until the next request would be."""
        now = self.clock()
        tokens, last = self.buckets.get(key, (self.burst, now))
        tokens = min(self.burst, tokens + (now - last) * self.rate)
        if tokens < 1:
            self.buckets[key] = (tokens, now)
            return (1 - tokens) / self.rate
        self.buckets[key] = (tokens - 1, now)
        if len(self.buckets) > self.max_keys:  # forget clients whose bucket has refilled
            full = now - self.burst / self.rate
            self.buckets = {k: v for k, v in self.buckets.items() if v[1] > full}
        return 0


def client_ip(scope) -> str:
    """The peer's address. Behind a proxy on this machine or a private network (Tailscale Funnel, Docker),
    the last X-Forwarded-For hop, which that proxy added, names the real client."""
    peer = (scope.get("client") or ("?", 0))[0]
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if ip.is_loopback or ip.is_private:
        for k, v in scope.get("headers") or []:
            if k == b"x-forwarded-for":
                hop = v.decode("latin-1").split(",")[-1].strip()
                if hop:
                    return hop
    return peer


def create_calendar_app(store: Store, rate: float = 0.5, burst: int = 30, clock=_time.monotonic):
    """The ASGI app for the public calendar port: the feed and /healthz, nothing else, no cookies."""
    bucket = TokenBucket(rate, burst, clock)
    base = {"x-content-type-options": "nosniff", "referrer-policy": "no-referrer", "x-robots-tag": "noindex"}

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        head = scope["method"] == "HEAD"

        async def reply(status: int, body: str, media: str = "text/plain", cache: str = "no-store", **extra):
            headers = {**base, "cache-control": cache, **extra}
            resp = Response(b"" if head else body.encode(), status, headers, media)
            if head:
                resp.headers["content-length"] = str(len(body.encode()))
            await resp(scope, receive, send)

        wait = bucket.take(client_ip(scope))
        if wait:
            await reply(429, "Too many requests.\n", **{"retry-after": str(max(1, round(wait)))})
            return
        path = scope["path"]
        if scope["method"] in ("GET", "HEAD"):
            if path == "/healthz":
                await reply(200, "ok\n")
                return
            m = FEED_PATH.match(path)
            if m:
                body = await asyncio.to_thread(_feed_body, store, m[1])
                if body is not None:
                    await reply(200, body, "text/calendar; charset=utf-8", "private, max-age=300",
                                **{"content-disposition": 'inline; filename="bounty.ics"'})
                    return
        await reply(404, "Not found.\n")

    return app


def _feed_body(store: Store, token: str) -> str | None:
    feed = feed_for(store, token)
    return render(store, feed) if feed else None
