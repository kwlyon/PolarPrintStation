"""Explicit, forward-only and transactional changes to station.sqlite3."""

from contextlib import closing
from pathlib import Path
import sqlite3
import sys

BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS printers (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL UNIQUE,
    serial TEXT NOT NULL COLLATE NOCASE, profile TEXT NOT NULL,
    enabled INTEGER NOT NULL, camera INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS printer_identity ON printers(serial) WHERE serial != '';
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, filename TEXT NOT NULL, local_path TEXT NOT NULL,
    target TEXT NOT NULL, assigned TEXT NOT NULL DEFAULT '', profile TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'Queued', detail TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL, estimate REAL, filament REAL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS single_assigned_job ON jobs(assigned)
    WHERE assigned != '' AND state IN
    ('Uploading', 'Starting', 'Printing', 'Stop requested', 'Needs review');
CREATE TABLE IF NOT EXISTS flags (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# Each migration lists individual SQL statements. executescript commits implicitly.
MIGRATIONS = {1: tuple(statement.strip() for statement in BASE_SCHEMA.split(";") if statement.strip())}
MIGRATIONS[2] = (
    """CREATE TABLE notifications (
        id TEXT PRIMARY KEY,
        job_id TEXT UNIQUE REFERENCES jobs(id) ON DELETE CASCADE,
        recipient TEXT,
        state TEXT NOT NULL,
        created INTEGER NOT NULL,
        completed INTEGER,
        attempted INTEGER,
        accepted INTEGER,
        due INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0,
        printer TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX notification_schedule ON notifications(state, due)",
)
MIGRATIONS[3] = (
    """CREATE TABLE prepared_models (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        manifest TEXT NOT NULL
    )""",
)
SCHEMA_VERSION = 3


def schema_version(connection):
    return connection.execute("PRAGMA user_version").fetchone()[0]


def migrate(connection):
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        current = schema_version(connection)
        if current > SCHEMA_VERSION:
            raise RuntimeError(f"Database schema {current} exceeds supported schema {SCHEMA_VERSION}")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            for statement in MIGRATIONS[version]:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version={version}")
    return SCHEMA_VERSION


def migrate_existing(path):
    path = Path(path).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5)) as connection:
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError(f"SQLite integrity check failed for {path}")
        return migrate(connection)


if __name__ == "__main__":
    for path in sys.argv[1:]:
        print(f"{path}: schema {migrate_existing(path)}")
