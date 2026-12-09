import sqlite3

import pytest

from bounty import migrations
from bounty.db import Store
from bounty.db_schema import BASE_SCHEMA


def test_a_new_database_is_at_the_latest_version(tmp_path):
    s = Store(tmp_path / "b.db")
    assert migrations.version(s.conn) == migrations.LATEST
    assert s.one("SELECT 1 FROM sqlite_master WHERE name = 'tasks_open_due'")


def test_a_pre_versioning_database_keeps_its_data(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript(BASE_SCHEMA)  # as the first release made it: no offered_by, user_version 0
    c.execute("INSERT INTO users (name, role, pw_hash, created) VALUES ('me', 'owner', 'x', 'now')")
    c.execute("INSERT INTO tasks (title, points, created) VALUES ('Old', 500, 'now')")
    c.execute("INSERT INTO entries (kind, points, at, recorded) VALUES ('earn', 500, 'now', 'now')")
    c.commit()
    c.close()
    s = Store(path)
    assert migrations.version(s.conn) == migrations.LATEST
    assert s.one("SELECT title, offered_by FROM tasks")["title"] == "Old"
    assert s.one("SELECT SUM(points) AS b FROM entries")["b"] == 500


def test_reopening_runs_nothing(tmp_path):
    Store(tmp_path / "b.db").conn.close()
    s = Store(tmp_path / "b.db")
    assert migrations.migrate(s.conn) == 0


def test_a_newer_database_is_refused(tmp_path):
    c = sqlite3.connect(tmp_path / "b.db")
    c.execute(f"PRAGMA user_version = {migrations.LATEST + 1}")
    c.close()
    with pytest.raises(RuntimeError, match="newer Bounty"):
        Store(tmp_path / "b.db")


def test_a_failed_step_leaves_the_previous_version(tmp_path, monkeypatch):
    def boom(conn):
        conn.execute("CREATE TABLE half_done (x)")
        raise sqlite3.OperationalError("boom")
    monkeypatch.setattr(migrations, "STEPS", [*migrations.STEPS, boom])
    monkeypatch.setattr(migrations, "LATEST", len(migrations.STEPS))
    with pytest.raises(sqlite3.OperationalError):
        Store(tmp_path / "b.db")
    c = sqlite3.connect(tmp_path / "b.db")
    assert c.execute("PRAGMA user_version").fetchone()[0] == migrations.LATEST - 1
    assert not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'half_done'").fetchone()
