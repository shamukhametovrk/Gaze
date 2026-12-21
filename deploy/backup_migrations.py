"""Migrate extracted backup data before touching the installed instance."""

from __future__ import annotations

import sqlite3
import uuid
import re
from contextlib import closing

from .backup import BackupError, BackupArchive
from .backup_history import HISTORY_VERSION

SQLITE_VERSION = 3
CLICKHOUSE_VERSION = 1


def _collectors(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS collectors (
        collector_id TEXT PRIMARY KEY, client_type TEXT NOT NULL,
        name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE)""")
    rows = db.execute("""SELECT collector_id,client_type FROM auth_sessions
        WHERE collector_id IS NOT NULL GROUP BY collector_id ORDER BY MIN(created_at),collector_id""").fetchall()
    prefixes = {"windows_agent": "Windows", "android": "Android", "browser_extension": "Browser"}
    for row in rows:
        original, kind = row
        canonical = str(uuid.UUID(original))
        if original != canonical:
            db.execute("UPDATE auth_sessions SET collector_id=? WHERE collector_id=?", (canonical, original))
        if db.execute("SELECT 1 FROM collectors WHERE collector_id=?", (canonical,)).fetchone():
            continue
        prefix = prefixes[kind]
        number = 1
        while db.execute("SELECT 1 FROM collectors WHERE name_key=?", (f"{prefix} {number}".casefold(),)).fetchone():
            number += 1
        name = f"{prefix} {number}"
        db.execute("INSERT INTO collectors VALUES(?,?,?,?)", (canonical, kind, name, name.casefold()))


def _collector_index(db: sqlite3.Connection) -> None:
    db.execute("CREATE INDEX IF NOT EXISTS idx_auth_sessions_collector ON auth_sessions(collector_id)")


SQLITE_MIGRATIONS = {1: _collectors, 2: _collector_index}


def validate_config(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise BackupError("Backup configuration is missing")
    for key, item in value.items():
        if (not isinstance(key, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", key)
                or not isinstance(item, str) or len(item) > 8192
                or any(ord(char) < 32 or ord(char) == 127 for char in item)):
            raise BackupError("Backup configuration contains invalid entries")
    return value


def prepare_archive(archive: BackupArchive) -> None:
    """Apply ordered migrations only to the extracted copy."""
    metadata = archive.metadata
    validate_config(metadata.get("config"))
    if "backup_schedule" in metadata:
        from .backup_schedule import validate_snapshot
        validate_snapshot(metadata["backup_schedule"])
    version = metadata.get("sqlite_schema_version")
    if type(version) is not int or not 1 <= version <= SQLITE_VERSION:
        raise BackupError(f"Unsupported SQLite schema {version}; backup from Gaze {metadata.get('gaze_version', 'unknown')}")
    if metadata.get("clickhouse_schema_version") != CLICKHOUSE_VERSION:
        raise BackupError(f"Unsupported ClickHouse schema {metadata.get('clickhouse_schema_version')}; "
                          f"backup from Gaze {metadata.get('gaze_version', 'unknown')}")
    if (archive.root / "history/activity.parquet").exists() and metadata.get("history_schema_version") not in (1, HISTORY_VERSION):
        raise BackupError(f"Unsupported history schema; backup from Gaze {metadata.get('gaze_version', 'unknown')}")
    database = archive.root / "auth/gaze.sqlite3"
    if not database.is_file():
        raise BackupError("Backup is missing the account database")
    try:
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            while version < SQLITE_VERSION:
                migration = SQLITE_MIGRATIONS.get(version)
                if migration is None:
                    raise BackupError(f"No SQLite migration from schema {version}")
                migration(db)
                version += 1
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("Migrated SQLite database failed integrity check")
        metadata["sqlite_schema_version"] = version
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError(f"SQLite migration failed: {exc}") from exc
