"""Daily backups: `<data>/backups/bounty-YYYYMMDD.db`, the newest KEEP kept.

SQLite's online backup API copies the live database page by page into a new file, consistent even while
the server runs. It reads through a connection of its own, in one step, so it sees one moment of the database (WAL)
and nobody waits for it. It writes to a temporary file and renames it, so a backup that exists is complete.

The scheduler calls `daily()` every minute; it makes at most one backup per day (in the owner's timezone).
To restore, stop Bounty and copy a backup over `<data>/bounty.db` (and delete any bounty.db-wal next to it).

Attached files are not in these backups: they live in the files folder (`<data>/files`, or $BOUNTY_FILES_DIR;
see attachments.py). Back that folder up with the rest of `<data>`. Its files are named by content, so a plain
copy or rsync is enough, and a restored database only refers to files by that name.
"""

import logging
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from . import access
from .db import Store, iso, now as utcnow

KEEP = 14
NAME = re.compile(r"^bounty-(\d{8})(?:-(\d{6}))?\.db$")
log = logging.getLogger("bounty.backup")


def folder(store: Store) -> Path | None:
    if store.path == ":memory:" or store.path.startswith("file:"):
        return None
    return Path(store.path).parent / "backups"


def _day(store: Store, at: datetime) -> str:
    return at.astimezone(access.server_zone(store)).strftime("%Y%m%d")


def make(store: Store, at: datetime | None = None, name: str | None = None) -> dict:
    """Write one backup now. `name` defaults to today's daily name; an existing file is replaced."""
    at = at or utcnow()
    d = folder(store)
    if d is None:
        raise ValueError("This database is in memory; there is nothing to back up.")
    d.mkdir(parents=True, exist_ok=True)
    path = d / (name or f"bounty-{_day(store, at)}.db")
    tmp = path.with_suffix(".db.part")
    tmp.unlink(missing_ok=True)
    src, dst = sqlite3.connect(store.path), sqlite3.connect(tmp)
    try:
        src.execute("PRAGMA busy_timeout = 5000")
        src.backup(dst, pages=-1)
        dst.execute("PRAGMA journal_mode = DELETE")  # one self-contained file, no -wal beside it
    finally:
        dst.close()
        src.close()
    tmp.replace(path)
    prune(store)
    return info(path)


def now_backup(store: Store, at: datetime | None = None) -> dict:
    """A backup on request ("Back up now"): its own file, so it never replaces today's daily one."""
    at = at or utcnow()
    local = at.astimezone(access.server_zone(store))
    return make(store, at, f"bounty-{local:%Y%m%d}-{local:%H%M%S}.db")


def daily(store: Store, at: datetime | None = None) -> dict | None:
    """Make today's backup unless it exists. Returns it when one was made."""
    d = folder(store)
    if d is None:
        return None
    at = at or utcnow()
    if (d / f"bounty-{_day(store, at)}.db").exists():
        return None
    # Once a day, let SQLite refresh the statistics it plans queries with, where they've gone stale (a bounded look).
    store.run("PRAGMA analysis_limit = 400")
    store.run("PRAGMA optimize")
    return make(store, at)


def info(path: Path) -> dict:
    st = path.stat()
    return {"name": path.name, "size": st.st_size, "created": iso(datetime.fromtimestamp(st.st_mtime).astimezone())}


def list_backups(store: Store) -> list[dict]:
    d = folder(store)
    if d is None or not d.is_dir():
        return []
    return [info(p) for p in sorted((p for p in d.iterdir() if NAME.match(p.name)), key=lambda p: p.name, reverse=True)]


def prune(store: Store, keep: int = KEEP) -> list[str]:
    """Keep the newest `keep` backups (names sort by date)."""
    d = folder(store)
    if d is None or not d.is_dir():
        return []
    old = sorted((p for p in d.iterdir() if NAME.match(p.name)), key=lambda p: p.name, reverse=True)[keep:]
    for p in old:
        p.unlink(missing_ok=True)
    return [p.name for p in old]
