"""Migration 0008: entry_draft table + full-snapshot columns on entry_version."""

import sqlite3

import pytest
from alembic import command
from alembic.config import Config

import backend.constants
from backend.constants import MIGRATIONS_PATH

PRE_DRAFTS = "8b4d0f2e6a31"
DRAFTS = "9c5e1a3f7b42"

# Just the tables migration 0008 touches, in the pre-0008 shape.
_OLD_SCHEMA = """
CREATE TABLE entry (id VARCHAR(36) PRIMARY KEY);
CREATE TABLE entry_version (
    id VARCHAR(36) PRIMARY KEY, entry_id VARCHAR(36), created_at DATETIME,
    body TEXT, tags TEXT, media_refs TEXT
);
CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY);
INSERT INTO entry VALUES ('e1');
INSERT INTO entry_version VALUES ('v1', 'e1', '2026-01-01 00:00:00', '<p>x</p>', '[]', '[]');
INSERT INTO alembic_version VALUES ('8b4d0f2e6a31');
"""


@pytest.fixture
def old_db(tmp_path, monkeypatch):
    db = tmp_path / "pre_drafts.db"
    con = sqlite3.connect(db)
    con.executescript(_OLD_SCHEMA)
    con.close()
    monkeypatch.setattr(backend.constants, "SQLITE_DB_URL", f"sqlite:///{db.as_posix()}")
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_PATH))
    return db, cfg


def _columns(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info('{table}')")}


def test_existing_versions_get_null_snapshot_fields(old_db):
    db, cfg = old_db
    command.upgrade(cfg, DRAFTS)
    con = sqlite3.connect(db)
    try:
        assert "entry_draft" in {
            r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        row = con.execute(
            "SELECT body, name, custom_metadata, theme, date_created, timezone "
            "FROM entry_version WHERE id = 'v1'"
        ).fetchone()
    finally:
        con.close()
    assert row == ("<p>x</p>", None, None, None, None, None)


def test_downgrade_removes_drafts_and_snapshot_columns(old_db):
    db, cfg = old_db
    command.upgrade(cfg, DRAFTS)
    command.downgrade(cfg, PRE_DRAFTS)
    con = sqlite3.connect(db)
    try:
        assert "name" not in _columns(con, "entry_version")
        assert not _columns(con, "entry_draft")
        assert con.execute("SELECT body FROM entry_version").fetchone() == ("<p>x</p>",)
    finally:
        con.close()
