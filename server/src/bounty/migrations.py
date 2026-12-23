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


def link_projects_and_labels(conn: sqlite3.Connection) -> None:
    """Make a project for each distinct `tasks.project` text and a label for each tag, per member, and point
    the tasks at them. Idempotent: rows already linked are left alone (scripts/bench.py reuses it after seeding)."""
    stamp = "strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')"
    conn.execute(f"""INSERT INTO projects (user_id, name, position, created)
        SELECT user_id, project, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY project), {stamp}
        FROM (SELECT DISTINCT user_id, project FROM tasks WHERE project != '' AND user_id IS NOT NULL) d
        WHERE NOT EXISTS (SELECT 1 FROM projects p WHERE p.user_id = d.user_id AND p.name = d.project)""")
    conn.execute("""UPDATE tasks SET project_id = (SELECT p.id FROM projects p WHERE p.user_id = tasks.user_id
        AND p.name = tasks.project) WHERE project != '' AND project_id IS NULL AND user_id IS NOT NULL""")
    conn.execute(f"""INSERT INTO labels (user_id, name, position, created)
        SELECT user_id, name, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY name), {stamp}
        FROM (SELECT DISTINCT t.user_id, j.value AS name FROM tasks t, json_each(t.tags) j
              WHERE t.user_id IS NOT NULL AND j.value != '') d
        WHERE NOT EXISTS (SELECT 1 FROM labels l WHERE l.user_id = d.user_id AND l.name = d.name)""")
    conn.execute("""INSERT OR IGNORE INTO task_labels (task_id, label_id)
        SELECT t.id, l.id FROM tasks t, json_each(t.tags) j JOIN labels l ON l.user_id = t.user_id AND l.name = j.value
        WHERE t.user_id IS NOT NULL""")
    conn.execute("UPDATE tasks SET position = id WHERE position = 0")


def _projects_sections_labels(conn: sqlite3.Connection) -> None:
    """Phase 3a, the task model: projects (nested), sections, labels, sub-tasks, priority, scheduled time,
    duration and manual order. The old `tasks.project` and `tasks.tags` text stay, kept in step with the
    projects and labels by tasks.py, so every older reader (exports, feeds, the API's `project` and `tags`) works."""
    conn.execute("""CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        parent_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
        color TEXT NOT NULL DEFAULT '',
        favorite INTEGER NOT NULL DEFAULT 0,
        archived INTEGER NOT NULL DEFAULT 0,
        position INTEGER NOT NULL DEFAULT 0,
        created TEXT NOT NULL,
        UNIQUE (user_id, name))""")
    conn.execute("""CREATE TABLE sections (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        position INTEGER NOT NULL DEFAULT 0,
        created TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE labels (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        color TEXT NOT NULL DEFAULT '',
        favorite INTEGER NOT NULL DEFAULT 0,
        position INTEGER NOT NULL DEFAULT 0,
        created TEXT NOT NULL,
        UNIQUE (user_id, name))""")
    conn.execute("""CREATE TABLE task_labels (
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        label_id INTEGER NOT NULL REFERENCES labels(id) ON DELETE CASCADE,
        PRIMARY KEY (task_id, label_id)) WITHOUT ROWID""")
    for col in ("project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL",
                "section_id INTEGER REFERENCES sections(id) ON DELETE SET NULL",
                "parent_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL",
                "priority INTEGER NOT NULL DEFAULT 4",
                "scheduled_at TEXT",
                "duration_min INTEGER",
                "position INTEGER NOT NULL DEFAULT 0"):
        conn.execute(f"ALTER TABLE tasks ADD COLUMN {col}")
    link_projects_and_labels(conn)
    conn.execute("CREATE INDEX projects_user ON projects(user_id, position)")
    conn.execute("CREATE INDEX sections_project ON sections(project_id, position)")
    conn.execute("CREATE INDEX labels_user ON labels(user_id, position)")
    conn.execute("CREATE INDEX task_labels_label ON task_labels(label_id, task_id)")
    conn.execute("CREATE INDEX tasks_project_status ON tasks(project_id, status)")
    conn.execute("CREATE INDEX tasks_user_project ON tasks(user_id, project_id, position)")
    conn.execute("CREATE INDEX tasks_parent ON tasks(parent_id) WHERE parent_id IS NOT NULL")
    conn.execute("CREATE INDEX tasks_section ON tasks(section_id) WHERE section_id IS NOT NULL")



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


def _goals_days_off(conn: sqlite3.Connection) -> None:
    """Phase 6: vacations (date ranges in the member's own calendar, `end_day` inclusive, NULL while it lasts),
    and indexes for insights and goals: completions by day, missed tasks by due day, ledger entries by time.
    Goals and weekdays off are user_settings (goals.py)."""
    conn.execute("""CREATE TABLE vacations (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        start_day TEXT NOT NULL,
        end_day TEXT,
        note TEXT NOT NULL DEFAULT '',
        created TEXT NOT NULL)""")
    conn.execute("CREATE INDEX vacations_user ON vacations(user_id, start_day)")
    conn.execute("CREATE INDEX tasks_user_done ON tasks(user_id, done_at, status) WHERE done_at IS NOT NULL")
    conn.execute("CREATE INDEX tasks_user_missed ON tasks(user_id, due) WHERE penalized = 1 AND done_at IS NULL")
    conn.execute("CREATE INDEX entries_user_at ON entries(user_id, at, kind, points)")


def _filters_search(conn: sqlite3.Connection) -> None:
    """Phase 4: saved filters, a layout per project, retry-safe bulk actions, and full-text search (filters.py).
    task_fts holds each task's title, notes and comments (rowid = the task's id), kept in step by triggers.
    Without FTS5 in this SQLite there is no index, and search falls back to LIKE."""
    conn.execute("""CREATE TABLE filters (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        query TEXT NOT NULL,
        color TEXT NOT NULL DEFAULT '',
        favorite INTEGER NOT NULL DEFAULT 0,
        position INTEGER NOT NULL DEFAULT 0,
        layout TEXT NOT NULL DEFAULT 'list',
        created TEXT NOT NULL)""")
    conn.execute("CREATE UNIQUE INDEX filters_name ON filters(user_id, name COLLATE NOCASE)")
    conn.execute("ALTER TABLE projects ADD COLUMN layout TEXT NOT NULL DEFAULT 'list'")
    conn.execute("""CREATE TABLE bulk_ops (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        idem_key TEXT NOT NULL,
        result TEXT NOT NULL,
        created TEXT NOT NULL,
        PRIMARY KEY (user_id, idem_key))""")
    conn.execute("CREATE INDEX tasks_user_scheduled ON tasks(user_id, scheduled_at) WHERE scheduled_at IS NOT NULL")
    try:
        conn.execute("CREATE VIRTUAL TABLE task_fts USING fts5(title, notes, comments,"
                     " tokenize = 'unicode61 remove_diacritics 2')")
    except sqlite3.OperationalError:
        return  # no FTS5 here
    conn.execute("""INSERT INTO task_fts (rowid, title, notes, comments)
        SELECT t.id, t.title, t.notes, COALESCE((SELECT group_concat(body, ' ') FROM comments c WHERE c.task_id = t.id), '')
        FROM tasks t""")
    conn.execute("""CREATE TRIGGER task_fts_insert AFTER INSERT ON tasks BEGIN
        INSERT INTO task_fts (rowid, title, notes, comments) VALUES (new.id, new.title, new.notes, ''); END""")
    conn.execute("""CREATE TRIGGER task_fts_update AFTER UPDATE OF title, notes ON tasks BEGIN
        UPDATE task_fts SET title = new.title, notes = new.notes WHERE rowid = new.id; END""")
    conn.execute("CREATE TRIGGER task_fts_delete AFTER DELETE ON tasks BEGIN DELETE FROM task_fts WHERE rowid = old.id; END")
    comments = ("UPDATE task_fts SET comments = COALESCE((SELECT group_concat(body, ' ') FROM comments"
                " WHERE task_id = {t}.task_id), '') WHERE rowid = {t}.task_id;")
    conn.execute(f"CREATE TRIGGER task_fts_comment_insert AFTER INSERT ON comments BEGIN {comments.format(t='new')} END")
    conn.execute(f"CREATE TRIGGER task_fts_comment_update AFTER UPDATE OF body ON comments BEGIN {comments.format(t='new')} END")
    conn.execute(f"CREATE TRIGGER task_fts_comment_delete AFTER DELETE ON comments BEGIN {comments.format(t='old')} END")


def _notification_extra(conn: sqlite3.Connection) -> None:
    # a stored notification keeps its reminder's {task, reminder, actions}, so the Android poller can show buttons
    conn.execute("ALTER TABLE notifications ADD COLUMN extra TEXT")


def _pressure_foundation(conn: sqlite3.Connection) -> None:
    """Pressure and recovery, P0: how long a task takes (`effort_min`, the member's estimate of the work, unlike
    `duration_min`, the calendar block), how much the member dreads it (1 to 5), a cue ("when and where I'll do it"),
    and the smallest first step. `users.last_active` is when the member last used the app (recovery.touch)."""
    for col in ("effort_min INTEGER", "dread INTEGER", "cue TEXT NOT NULL DEFAULT ''",
                "first_step TEXT NOT NULL DEFAULT ''"):
        conn.execute(f"ALTER TABLE tasks ADD COLUMN {col}")
    conn.execute("ALTER TABLE users ADD COLUMN last_active TEXT")


def _rescue(conn: sqlite3.Connection) -> None:
    """P1: an overdue task in its rescue window gets one soft notice (recovery.py); this marks it sent."""
    conn.execute("ALTER TABLE tasks ADD COLUMN overdue_noticed INTEGER NOT NULL DEFAULT 0")


def _work_sessions(conn: sqlite3.Connection) -> None:
    """P3: work sessions (work.py), a five-minute start with permission to stop. `tasks.worked_min` is the sum of a
    task's finished sessions, kept in step by work.py, so a list needs no join to show progress."""
    conn.execute("""CREATE TABLE work_sessions (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        started TEXT NOT NULL,
        planned_min INTEGER NOT NULL,
        ended TEXT,
        minutes INTEGER,
        outcome TEXT CHECK (outcome IN ('done', 'stopped', 'expired')))""")
    conn.execute("CREATE UNIQUE INDEX work_sessions_running ON work_sessions(user_id) WHERE ended IS NULL")
    conn.execute("CREATE INDEX work_sessions_task ON work_sessions(task_id, ended)")
    conn.execute("CREATE INDEX work_sessions_user ON work_sessions(user_id, started)")
    conn.execute("ALTER TABLE tasks ADD COLUMN worked_min INTEGER NOT NULL DEFAULT 0")


def _stuck(conn: sqlite3.Connection) -> None:
    """P7: "I'm stuck" signals to the reviewer (avoidance.py). Resolved when the reviewer answers or marks it."""
    conn.execute("""CREATE TABLE stuck (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        note TEXT NOT NULL DEFAULT '',
        created TEXT NOT NULL,
        resolved_at TEXT)""")
    conn.execute("CREATE INDEX stuck_user ON stuck(user_id, resolved_at)")
    conn.execute("CREATE INDEX stuck_task ON stuck(task_id)")
    conn.execute("CREATE INDEX activity_user_kind ON activity(user_id, kind, at)")


def _allowance(conn: sqlite3.Connection) -> None:
    """P5: the daily allowance (allowance.py). `allowance_days` holds each local day's budget (it only rises within
    the day) and the minutes given back; `snapshot` is the pressure computation behind it, kept for calibration.
    `pauses` are hard weeks. `usage` is what paired apps report (POST /api/v1/usage), local `day` fixed at receipt."""
    conn.execute("""CREATE TABLE allowance_days (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        day TEXT NOT NULL,
        budget_min INTEGER NOT NULL,
        load REAL NOT NULL,
        bonus_min INTEGER NOT NULL DEFAULT 0,
        snapshot TEXT NOT NULL DEFAULT '{}',
        computed_at TEXT NOT NULL,
        PRIMARY KEY (user_id, day))""")
    conn.execute("""CREATE TABLE pauses (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        first_day TEXT NOT NULL,
        last_day TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        created TEXT NOT NULL)""")
    conn.execute("CREATE INDEX pauses_user ON pauses(user_id, first_day)")
    conn.execute("""CREATE TABLE usage (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        app_id INTEGER REFERENCES apps(id) ON DELETE SET NULL,
        item TEXT NOT NULL DEFAULT '',
        seconds INTEGER NOT NULL,
        at TEXT NOT NULL,
        day TEXT NOT NULL,
        idem_key TEXT NOT NULL UNIQUE,
        session TEXT,
        free INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("CREATE INDEX usage_user_day ON usage(user_id, day)")


def _bundles(conn: sqlite3.Connection) -> None:
    """P6: temptation bundles (bundles.py): while a work session on the task runs, an app's item is free. `item` is
    the app's own opaque name ('' for anything in that app); Bounty learns no prices."""
    conn.execute("""CREATE TABLE bundles (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        app_id INTEGER NOT NULL REFERENCES apps(id) ON DELETE CASCADE,
        item TEXT NOT NULL DEFAULT '',
        created TEXT NOT NULL)""")
    conn.execute("CREATE INDEX bundles_task ON bundles(task_id)")
    conn.execute("CREATE INDEX bundles_user ON bundles(user_id)")


def _partners(conn: sqlite3.Connection) -> None:
    """Reviewers become accountability partners (members.py, failures.py). A partner has no powers: they are told
    about the member's failures, nothing more. So nothing waits on anyone any more: tasks awaiting review count as
    finished (their points were paid at check-off) and pending change requests are cancelled. `contacts` are the
    members someone lets offer them tasks, seeded from who already offered them one. `failures` is append-only."""
    conn.execute("ALTER TABLE reviewers RENAME TO partners")
    conn.execute("ALTER TABLE partners RENAME COLUMN reviewer_id TO partner_id")
    conn.execute("DROP INDEX reviewers_reviewer")
    conn.execute("CREATE INDEX partners_partner ON partners(partner_id)")
    stamp = "strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')"
    conn.execute(f"UPDATE tasks SET status = 'approved', reviewed_at = COALESCE(done_at, {stamp}) WHERE status = 'done'")
    conn.execute(f"UPDATE changes SET status = 'cancelled', decided_at = {stamp} WHERE status = 'pending'")
    conn.execute("""CREATE TABLE contacts (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        contact_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created TEXT NOT NULL,
        PRIMARY KEY (user_id, contact_id),
        CHECK (user_id != contact_id))""")
    conn.execute("CREATE INDEX contacts_contact ON contacts(contact_id)")
    conn.execute(f"INSERT OR IGNORE INTO contacts (user_id, contact_id, created) SELECT DISTINCT user_id, from_user_id,"
                 f" {stamp} FROM offers WHERE from_user_id IS NOT NULL AND from_user_id != user_id")
    # task_id and given_by aren't foreign keys: a failure outlives the task and the giver, and rows never change.
    conn.execute("""CREATE TABLE failures (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        task_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        due TEXT NOT NULL,
        penalty INTEGER NOT NULL DEFAULT 0,
        given_by INTEGER,
        given_name TEXT NOT NULL DEFAULT '',
        private INTEGER NOT NULL DEFAULT 0,
        at TEXT NOT NULL,
        UNIQUE (task_id))""")
    conn.execute("CREATE INDEX failures_user ON failures(user_id, id)")
    for op in ("UPDATE", "DELETE"):
        conn.execute(f"CREATE TRIGGER failures_no_{op.lower()} BEFORE {op} ON failures"
                     " BEGIN SELECT RAISE(ABORT, 'Failures are append-only.'); END")


def _together(conn: sqlite3.Connection) -> None:
    """Working with other members without power over them (sharing.py, board.py, work.py). `project_members`: who a
    project is shared with (the owner is `projects.user_id`). `posts`: the bounty board, tasks anyone allowed may
    claim. Offers may name a shared project (`offers.project_id`). Work sessions may be shared ("focus together"):
    `together`, and `group_id`, the first session of the group."""
    conn.execute("""CREATE TABLE project_members (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created TEXT NOT NULL,
        PRIMARY KEY (project_id, user_id))""")
    conn.execute("CREATE INDEX project_members_user ON project_members(user_id)")
    conn.execute("""CREATE TABLE posts (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        from_name TEXT NOT NULL,
        project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
        title TEXT NOT NULL,
        notes TEXT NOT NULL DEFAULT '',
        points INTEGER NOT NULL,
        penalty INTEGER NOT NULL DEFAULT 0,
        tags TEXT NOT NULL DEFAULT '[]',
        due TEXT,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'claimed', 'withdrawn')),
        claimed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        idem_key TEXT UNIQUE,
        created TEXT NOT NULL,
        decided_at TEXT)""")
    conn.execute("CREATE INDEX posts_open ON posts(status, project_id)")
    conn.execute("CREATE INDEX posts_user ON posts(user_id, id)")
    conn.execute("ALTER TABLE offers ADD COLUMN project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL")
    conn.execute("ALTER TABLE work_sessions ADD COLUMN together INTEGER NOT NULL DEFAULT 0")
    conn.execute("ALTER TABLE work_sessions ADD COLUMN group_id INTEGER")
    conn.execute("CREATE INDEX work_sessions_group ON work_sessions(group_id) WHERE group_id IS NOT NULL")


def _join_links(conn: sqlite3.Connection) -> None:
    """Join links: a member lets someone sign up (signup.py). Single use; only the token's sha256 is kept."""
    conn.execute("""CREATE TABLE join_links (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        label TEXT NOT NULL DEFAULT '',
        token_hash TEXT NOT NULL UNIQUE,
        created TEXT NOT NULL,
        expires TEXT NOT NULL,
        used_by INTEGER REFERENCES users(id),
        used TEXT,
        revoked INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("CREATE INDEX join_links_user ON join_links(user_id)")


def _accounts(conn: sqlite3.Connection) -> None:
    """Account upkeep (accounts.py). `users.disabled`: when the account was closed (no sign-in, no penalties, no
    notifications; the data and ledger stay). Sessions remember when they were last used, and expire after a while
    unused. A partner must accept (`partners.accepted`; existing partners count as accepted). Password reset links
    (single use, sha256 only) and blocks."""
    conn.execute("ALTER TABLE users ADD COLUMN disabled TEXT")
    conn.execute("ALTER TABLE sessions ADD COLUMN last_used TEXT")
    conn.execute("ALTER TABLE sessions ADD COLUMN agent TEXT")
    conn.execute("UPDATE sessions SET last_used = created")
    conn.execute("CREATE INDEX sessions_user ON sessions(user_id)")
    conn.execute("ALTER TABLE partners ADD COLUMN accepted TEXT")
    conn.execute("UPDATE partners SET accepted = created")
    conn.execute("""CREATE TABLE reset_links (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        made_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        token_hash TEXT NOT NULL UNIQUE,
        created TEXT NOT NULL,
        expires TEXT NOT NULL,
        used TEXT)""")
    conn.execute("CREATE INDEX reset_links_user ON reset_links(user_id)")
    conn.execute("""CREATE TABLE blocks (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        blocked_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created TEXT NOT NULL,
        PRIMARY KEY (user_id, blocked_id),
        CHECK (user_id != blocked_id))""")
    conn.execute("CREATE INDEX blocks_blocked ON blocks(blocked_id)")


def _give(conn: sqlite3.Connection) -> None:
    """Giving a task you already have (give.py): an offer or a board post made from it remembers the task, which
    leaves your list once it is accepted or claimed."""
    for table in ("offers", "posts"):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN source_task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL")
        conn.execute(f"CREATE INDEX {table}_source ON {table}(source_task_id) WHERE source_task_id IS NOT NULL")


def _multi_claim(conn: sqlite3.Connection) -> None:
    """Bounties more than one person can claim, or one person more than once (board.py): `slots` claims in all
    (0: no limit), `per_person` each (0: no limit). Every claim is a row of `post_claims`; the old single claims too."""
    conn.execute("ALTER TABLE posts ADD COLUMN slots INTEGER NOT NULL DEFAULT 1")
    conn.execute("ALTER TABLE posts ADD COLUMN per_person INTEGER NOT NULL DEFAULT 1")
    conn.execute("""CREATE TABLE post_claims (
        id INTEGER PRIMARY KEY,
        post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        created TEXT NOT NULL)""")
    conn.execute("CREATE INDEX post_claims_post ON post_claims(post_id, user_id)")
    conn.execute("INSERT INTO post_claims (post_id, user_id, task_id, created) SELECT id, claimed_by, task_id,"
                 " COALESCE(decided_at, created) FROM posts WHERE claimed_by IS NOT NULL")


def _speed(conn: sqlite3.Connection) -> None:
    """An index for repeating tasks (streaks, avoidance) and the change log behind GET /api/sync (sync.py).

    A later step that rebuilds `tasks`, `offers` or `posts` drops these triggers with the table: make them again."""
    conn.execute("CREATE INDEX tasks_user_repeating ON tasks(user_id, id)"
                 " WHERE series IS NOT NULL OR rrule IS NOT NULL")
    conn.execute("CREATE TABLE task_log (seq INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,"
                 " task_id INTEGER NOT NULL)")
    conn.execute("CREATE UNIQUE INDEX task_log_task ON task_log(task_id, user_id)")
    conn.execute("CREATE INDEX task_log_user ON task_log(user_id, seq)")
    # Delete then insert, not REPLACE: a trigger takes the conflict rule of the statement that fired it.
    log = ("DELETE FROM task_log WHERE task_id = {t} AND user_id = {u};"
           " INSERT INTO task_log (user_id, task_id) VALUES ({u}, {t});")
    new, old = log.format(t="NEW.id", u="NEW.user_id"), log.format(t="OLD.id", u="OLD.user_id")
    conn.execute(f"CREATE TRIGGER task_log_insert AFTER INSERT ON tasks BEGIN {new} END")
    conn.execute(f"CREATE TRIGGER task_log_update AFTER UPDATE ON tasks BEGIN {new} END")
    conn.execute(f"CREATE TRIGGER task_log_moved AFTER UPDATE OF user_id ON tasks WHEN OLD.user_id != NEW.user_id"
                 f" BEGIN {old} END")
    conn.execute(f"CREATE TRIGGER task_log_delete AFTER DELETE ON tasks BEGIN {old} END")
    # What a task's `given` shows (tasks.GIVEN_SQL): the offer or post giving it away, and the other member's name.
    given = ("DELETE FROM task_log WHERE task_id = {r}.source_task_id;"
             " INSERT INTO task_log (user_id, task_id) SELECT user_id, id FROM tasks WHERE id = {r}.source_task_id;")
    for table in ("offers", "posts"):
        for event, rows in (("INSERT", ("NEW",)), ("UPDATE", ("OLD", "NEW")), ("DELETE", ("OLD",))):
            for r in rows:
                conn.execute(f"CREATE TRIGGER task_log_{table}_{event.lower()}_{r.lower()} AFTER {event} ON {table}"
                             f" WHEN {r}.source_task_id IS NOT NULL BEGIN {given.format(r=r)} END")
    named = "SELECT source_task_id FROM offers WHERE user_id = NEW.id AND status = 'pending' AND source_task_id IS NOT NULL"
    conn.execute(f"CREATE TRIGGER task_log_renamed AFTER UPDATE OF name ON users BEGIN"
                 f" DELETE FROM task_log WHERE task_id IN ({named});"
                 f" INSERT INTO task_log (user_id, task_id) SELECT user_id, id FROM tasks WHERE id IN ({named}); END")


STEPS: list[Callable[[sqlite3.Connection], None]] = [_base, _indexes, _members, _data_and_calendar,
                                                     _projects_sections_labels, _comments_attachments_activity,
                                                     _reminders, _goals_days_off,
                                                     _filters_search, _notification_extra,
                                                     _pressure_foundation, _rescue, _work_sessions, _stuck,
                                                     _allowance, _bundles, _partners, _together, _join_links,
                                                     _accounts, _give, _multi_claim, _speed]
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
