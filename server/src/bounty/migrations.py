"""Versioned schema changes. The database's `PRAGMA user_version` is the number of steps applied.

Add a step by appending to STEPS; never edit or reorder one that has shipped. Each step runs in its
own transaction with the version bump, so a crash leaves the database at a step boundary.

Step 1 is the schema as it stood before versioning. Databases from then report version 0 but
already have the tables, so step 1 must be safe on them (CREATE ... IF NOT EXISTS, guarded ALTERs).
"""

import sqlite3
from collections.abc import Callable

from .db_schema import BASE_SCHEMA


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _base(conn: sqlite3.Connection) -> None:
    for stmt in BASE_SCHEMA.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    if "offered_by" not in _columns(conn, "tasks"):
        conn.execute("ALTER TABLE tasks ADD COLUMN offered_by TEXT")


def _indexes(conn: sqlite3.Connection) -> None:
    """Indexes for the queries the app and the scheduler run every minute."""
    conn.execute("CREATE INDEX IF NOT EXISTS tasks_open_due ON tasks(due) WHERE status = 'open'")
    conn.execute("CREATE INDEX IF NOT EXISTS tasks_done_at ON tasks(done_at) WHERE done_at IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS tasks_series ON tasks(series) WHERE series IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS entries_task ON entries(task_id) WHERE task_id IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS entries_app ON entries(app_id) WHERE app_id IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS inbox_status ON inbox(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS notifications_role ON notifications(role, id)")


def _data_and_calendar(conn: sqlite3.Connection) -> None:
    """Phase 7: templates, calendar feeds, and the keys that make imports idempotent.
    Each table has a nullable user_id: the user it belongs to (scoped per member later)."""
    conn.execute("""CREATE TABLE IF NOT EXISTS templates (
        id INTEGER PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        tasks TEXT NOT NULL DEFAULT '[]',
        created TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cal_feeds (
        id INTEGER PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL UNIQUE,
        privacy TEXT NOT NULL DEFAULT 'title' CHECK (privacy IN ('busy', 'title', 'full')),
        created TEXT NOT NULL,
        revoked INTEGER NOT NULL DEFAULT 0
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS import_keys (
        key TEXT PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        ref TEXT NOT NULL DEFAULT '',
        created TEXT NOT NULL
    )""")


STEPS: list[Callable[[sqlite3.Connection], None]] = [_base, _indexes, _data_and_calendar]
LATEST = len(STEPS)


def version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> int:
    """Bring the database up to LATEST. Returns how many steps ran."""
    have = version(conn)
    if have > LATEST:
        raise RuntimeError(f"This database is from a newer Bounty (schema {have}, this build knows {LATEST}). "
                           "Upgrade Bounty instead of downgrading it.")
    for n in range(have, LATEST):
        conn.execute("BEGIN IMMEDIATE")
        try:
            STEPS[n](conn)
            conn.execute(f"PRAGMA user_version = {n + 1}")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    return LATEST - have
