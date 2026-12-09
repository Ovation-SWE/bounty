"""SQLite storage. One file, one connection, one lock: Bounty serves one household.

Points are stored as integer hundredths ("cents") so metered spends of 0.37 pt add up exactly.
"""

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import migrations


def now() -> datetime:
    return datetime.now(UTC)


def iso(t: datetime | None = None) -> str:
    return (t or now()).astimezone(UTC).isoformat(timespec="seconds")


def parse_time(s: str) -> datetime:
    """An ISO 8601 time. A time without an offset is taken as UTC."""
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def cents(points: float) -> int:
    return round(points * 100)


def points(c: int) -> float:
    return c / 100


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        # Safe with WAL (a power cut can lose the last commits, never corrupt), and far fewer fsyncs on a NAS.
        self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self.lock = threading.RLock()
        with self.lock:
            migrations.migrate(self.conn)

    @contextmanager
    def tx(self):
        """One transaction. Nested calls join the outer one."""
        with self.lock:
            if self.conn.in_transaction:
                yield self.conn
                return
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            self.conn.execute("COMMIT")

    @property
    def revision(self) -> int:
        """Rows changed since this process opened the database. Any write moves it, so a client can poll
        it cheaply and refetch only when it moved (pair it with a per-process id; it restarts at 0)."""
        with self.lock:
            return self.conn.total_changes

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def all(self, sql: str, *args) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def run(self, sql: str, *args) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, args)

    def setting(self, key: str, default=None):
        row = self.one("SELECT value FROM settings WHERE key = ?", key)
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value) -> None:
        if value is None:
            self.run("DELETE FROM settings WHERE key = ?", key)
        else:
            self.run("INSERT INTO settings (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", key, json.dumps(value))

    def settings(self) -> dict:
        return {r["key"]: json.loads(r["value"]) for r in self.all("SELECT key, value FROM settings")}

    # --- each person's own settings (timezone, reminderMinutes, ntfyTopic) ---------------------------

    def user_setting(self, user_id: int | None, key: str, default=None):
        if user_id is None:
            return default
        row = self.one("SELECT value FROM user_settings WHERE user_id = ? AND key = ?", user_id, key)
        return json.loads(row["value"]) if row else default

    def set_user_setting(self, user_id: int, key: str, value) -> None:
        if value is None:
            self.run("DELETE FROM user_settings WHERE user_id = ? AND key = ?", user_id, key)
        else:
            self.run("INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?) "
                     "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value", user_id, key, json.dumps(value))
