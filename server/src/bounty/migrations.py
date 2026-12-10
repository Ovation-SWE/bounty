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


# Data that belongs to someone, and who that was before members existed (the one owner).
OWNED = ("tasks", "entries", "apps", "inbox", "offers", "invites", "changes")
# Settings that are each person's own. Server-wide ones (publicUrl, ntfyServer, ntfyToken, VAPID) stay in `settings`.
PERSONAL = ("timezone", "reminderMinutes", "ntfyTopic")


def _members(conn: sqlite3.Connection) -> None:
    """Members with separate wallets. The one owner becomes the first member (an admin) and keeps every row;
    the partner becomes a member and the owner's reviewer. Notifications go to a user, not a role."""
    def one(sql, *args):
        r = conn.execute(sql, args).fetchone()
        return r[0] if r else None

    owner = one("SELECT id FROM users WHERE role = 'owner' ORDER BY id LIMIT 1")
    partner = one("SELECT id FROM users WHERE role = 'partner' ORDER BY id LIMIT 1")

    # users: owner/partner -> admin/member. A CHECK can't be altered, so rebuild it, keeping ids.
    conn.execute("""CREATE TABLE users_new (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
        pw_hash TEXT NOT NULL,
        created TEXT NOT NULL)""")
    conn.execute("INSERT INTO users_new (id, name, role, pw_hash, created) SELECT id, name,"
                 " CASE role WHEN 'owner' THEN 'admin' ELSE 'member' END, pw_hash, created FROM users")
    conn.execute("DROP TABLE users")
    conn.execute("ALTER TABLE users_new RENAME TO users")

    conn.execute("""CREATE TABLE reviewers (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        reviewer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created TEXT NOT NULL,
        CHECK (user_id != reviewer_id))""")
    conn.execute("CREATE INDEX reviewers_reviewer ON reviewers(reviewer_id)")
    if owner and partner:
        conn.execute("INSERT INTO reviewers (user_id, reviewer_id, created) VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'))",
                     (owner, partner))

    for table in OWNED:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER REFERENCES users(id)")
        conn.execute(f"UPDATE {table} SET user_id = ?", (owner,))
    # A pairing belongs to whoever approves it; one still waiting belongs to nobody yet.
    conn.execute("ALTER TABLE pairs ADD COLUMN user_id INTEGER REFERENCES users(id)")
    conn.execute("UPDATE pairs SET user_id = ? WHERE status IN ('approved', 'claimed')", (owner,))

    # notifications: addressed by role -> by user. Rebuilt, since `role` was NOT NULL and indexed.
    conn.execute("""CREATE TABLE notifications_new (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        body TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL DEFAULT '',
        at TEXT NOT NULL)""")
    conn.execute("INSERT INTO notifications_new (id, user_id, title, body, url, at)"
                 " SELECT id, CASE role WHEN 'owner' THEN ? WHEN 'partner' THEN ? END, title, body, url, at"
                 " FROM notifications WHERE CASE role WHEN 'owner' THEN ? WHEN 'partner' THEN ? END IS NOT NULL",
                 (owner, partner, owner, partner))
    conn.execute("DROP TABLE notifications")
    conn.execute("ALTER TABLE notifications_new RENAME TO notifications")

    # Personal settings move from the household's settings to each person's.
    conn.execute("""CREATE TABLE user_settings (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        PRIMARY KEY (user_id, key))""")
    moves = [("timezone", owner, "timezone"), ("timezone", partner, "timezone"),
             ("reminderMinutes", owner, "reminderMinutes"),
             ("ntfyOwnerTopic", owner, "ntfyTopic"), ("ntfyPartnerTopic", partner, "ntfyTopic")]
    for old, uid, new in moves:
        if uid is not None:
            conn.execute("INSERT OR REPLACE INTO user_settings (user_id, key, value)"
                         " SELECT ?, ?, value FROM settings WHERE key = ?", (uid, new, old))
    conn.execute("DELETE FROM settings WHERE key IN ('timezone', 'reminderMinutes', 'ntfyOwnerTopic', 'ntfyPartnerTopic')")

    conn.execute("CREATE INDEX entries_user ON entries(user_id, id)")
    conn.execute("CREATE INDEX tasks_user_status ON tasks(user_id, status)")
    conn.execute("CREATE INDEX tasks_user_open_due ON tasks(user_id, due) WHERE status = 'open'")
    conn.execute("CREATE INDEX tasks_user_done_at ON tasks(user_id, done_at) WHERE done_at IS NOT NULL")
    conn.execute("CREATE INDEX inbox_user ON inbox(user_id, status)")
    conn.execute("CREATE INDEX offers_user ON offers(user_id, status)")
    conn.execute("CREATE INDEX offers_from ON offers(from_user_id) WHERE from_user_id IS NOT NULL")
    conn.execute("CREATE INDEX changes_user ON changes(user_id, status)")
    conn.execute("CREATE INDEX apps_user ON apps(user_id)")
    conn.execute("CREATE INDEX invites_user ON invites(user_id)")
    conn.execute("CREATE INDEX notifications_user ON notifications(user_id, id)")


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


def _comments_attachments_activity(conn: sqlite3.Connection) -> None:
    """Phase 3b: comments and attachments on a task, and the append-only activity log.

    `user_id` is always the task's member (whose data it is); `author_id` / `actor_id` is who did it (the member
    or their reviewer). Deleting a task takes its comments and attachment rows with it (the files are swept by
    attachments.sweep); the activity log keeps its rows, with no foreign keys, and refuses UPDATE and DELETE."""
    conn.execute("""CREATE TABLE comments (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        body TEXT NOT NULL,
        created TEXT NOT NULL,
        edited TEXT)""")
    conn.execute("CREATE INDEX comments_task ON comments(task_id, id)")
    conn.execute("CREATE INDEX comments_user ON comments(user_id)")
    conn.execute("""CREATE TABLE attachments (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        comment_id INTEGER REFERENCES comments(id) ON DELETE CASCADE,
        author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        name TEXT NOT NULL,
        mime TEXT NOT NULL,
        size INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        path TEXT NOT NULL,
        created TEXT NOT NULL)""")
    conn.execute("CREATE INDEX attachments_task ON attachments(task_id, id)")
    conn.execute("CREATE INDEX attachments_user ON attachments(user_id)")
    conn.execute("CREATE INDEX attachments_path ON attachments(path)")
    conn.execute("""CREATE TABLE activity (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL,
        actor_id INTEGER,
        task_id INTEGER,
        kind TEXT NOT NULL,
        data TEXT NOT NULL DEFAULT '{}',
        at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX activity_user ON activity(user_id, id)")
    conn.execute("CREATE INDEX activity_task ON activity(task_id) WHERE task_id IS NOT NULL")
    for op in ("UPDATE", "DELETE"):
        conn.execute(f"CREATE TRIGGER activity_no_{op.lower()} BEFORE {op} ON activity"
                     " BEGIN SELECT RAISE(ABORT, 'The activity log is append-only.'); END")



def _reminders(conn: sqlite3.Connection) -> None:
    """Phase 5: reminders, several per task (see reminders.py). The scheduler reads only rows whose
    next_fire_at has come, through a partial index. `transition` is a location reminder's trigger."""
    conn.execute("""CREATE TABLE reminders (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK (kind IN ('absolute', 'relative', 'location')),
        at TEXT,
        repeat_min INTEGER,
        offset_min INTEGER,
        anchor TEXT CHECK (anchor IN ('due', 'scheduled')),
        lat REAL,
        lng REAL,
        radius_m INTEGER,
        transition TEXT CHECK (transition IN ('arrive', 'leave')),
        place_name TEXT,
        next_fire_at TEXT,
        fired_at TEXT,
        snoozed_until TEXT,
        idem_key TEXT,
        created TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL)""")
    conn.execute("CREATE INDEX reminders_next ON reminders(next_fire_at) WHERE next_fire_at IS NOT NULL")
    conn.execute("CREATE INDEX reminders_task ON reminders(task_id)")
    conn.execute("CREATE INDEX reminders_user ON reminders(user_id, kind)")
    conn.execute("CREATE UNIQUE INDEX reminders_idem ON reminders(user_id, idem_key) WHERE idem_key IS NOT NULL")



STEPS: list[Callable[[sqlite3.Connection], None]] = [_base, _indexes, _members, _data_and_calendar,
                                                     _comments_attachments_activity, _reminders]
LATEST = len(STEPS)


def version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> int:
    """Bring the database up to LATEST. Returns how many steps ran."""
    have = version(conn)
    if have > LATEST:
        raise RuntimeError(f"This database is from a newer Bounty (schema {have}, this build knows {LATEST}). "
                           "Upgrade Bounty instead of downgrading it.")
    # A step may rebuild a table (SQLite can't alter a constraint). With foreign keys on, dropping the old
    # table would cascade into the rows that point at it, so they're off while steps run and checked after.
    fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for n in range(have, LATEST):
            conn.execute("BEGIN IMMEDIATE")
            try:
                STEPS[n](conn)
                bad = conn.execute("PRAGMA foreign_key_check").fetchall()
                if bad:
                    raise sqlite3.IntegrityError(f"Migration step {n + 1} broke {len(bad)} references, e.g. {tuple(bad[0])}.")
                conn.execute(f"PRAGMA user_version = {n + 1}")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
    finally:
        conn.execute(f"PRAGMA foreign_keys = {'ON' if fk else 'OFF'}")
    return LATEST - have
