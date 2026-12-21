"""Coordinate consistent SQLite and ClickHouse backups for the Gaze CLI."""

from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import uuid
from contextlib import closing
from contextvars import ContextVar
from pathlib import Path

from deploy import gaze, backup_schedule, backup_state
from deploy.backup import BackupError, create_backup, inspect_backup
from deploy.backup import is_encrypted_backup
from deploy.backup_history import COLUMNS, LEGACY_COLUMNS, HISTORY_VERSION, TABLE_DEFINITION, ensure_parquet_support
from deploy.backup_migrations import CLICKHOUSE_VERSION, SQLITE_VERSION, prepare_archive, validate_config

PAUSE_SECONDS = 120
MAX_PAUSE_SECONDS = 300
RESUME_RESERVE_SECONDS = 90
_deadline: ContextVar[float | None] = ContextVar("backup_deadline", default=None)


def _remaining(limit: float) -> float:
    deadline = _deadline.get()
    remaining = limit if deadline is None else min(limit, deadline - time.monotonic())
    if remaining <= 0:
        raise BackupError("Backup time budget exhausted")
    return remaining


def _services() -> set[str]:
    result = _compose("ps", "--status", "running", "--services", timeout=15)
    return set(result.stdout.split())


def _compose_command(*args: str) -> list[str]:
    return ["docker", "compose", "--project-name", "gaze", "--project-directory", str(gaze.ROOT),
            "-f", str(gaze.COMPOSE), "--env-file", str(gaze.ENV), *args]


def _compose(*args: str, timeout: int = 150) -> subprocess.CompletedProcess[str]:
    command = _compose_command(*args)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=_remaining(timeout))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackupError(f"Docker Compose operation failed: {exc}") from exc
    if result.returncode:
        raise BackupError((result.stderr or result.stdout).strip() or "Docker Compose operation failed")
    return result


def _sql(query: str, *, timeout: int = PAUSE_SECONDS) -> str:
    # The password is expanded inside the container; it is absent from host argv.
    result = _compose("exec", "-T", "clickhouse", "sh", "-c",
             'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query "$1"',
             "gaze-backup", query, timeout=timeout)
    return result.stdout.strip()


def _stream_sql(query: str, *, source: Path | None = None, destination: Path | None = None) -> None:
    command = _compose_command("exec", "-T", "clickhouse", "sh", "-c",
        'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query "$1"',
        "gaze-backup", query)
    from contextlib import ExitStack
    try:
        with ExitStack() as stack:
            stdin = stack.enter_context(source.open("rb")) if source else subprocess.DEVNULL
            if destination:
                destination.parent.mkdir(parents=True, exist_ok=True)
            stdout = stack.enter_context(destination.open("wb")) if destination else subprocess.DEVNULL
            result = subprocess.run(command, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE,
                                    timeout=_remaining(PAUSE_SECONDS))
            if result.returncode:
                raise BackupError(result.stderr.decode("utf-8", errors="replace").strip() or "ClickHouse stream failed")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackupError(f"ClickHouse stream failed: {exc}") from exc


def _database() -> str:
    name = gaze.config().get("CLICKHOUSE_DB", "gaze")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise BackupError("Invalid ClickHouse database name")
    return name


def _parquet_backup(destination: Path) -> None:
    # ClickHouse 24.8 cannot write UUID directly to Parquet.
    fields = "toString(interval_id) AS interval_id, toString(collector_id) AS collector_id, " + ", ".join(COLUMNS.split(", ")[2:])
    database = _database()
    # An update can take a safety snapshot before the new API migrates the table.
    versioned = _sql(f"SELECT hasColumnInTable('{database}', 'activity_intervals', 'revision')")
    if versioned == "0":
        fields = fields.removesuffix(", revision") + ", toUInt64(0) AS revision"
    _stream_sql(f"SELECT {fields} FROM {database}.activity_intervals FINAL "
                "ORDER BY interval_id, revision DESC LIMIT 1 BY interval_id FORMAT Parquet",
                destination=destination)


def _wait_clickhouse() -> None:
    deadline = time.monotonic() + _remaining(60)
    consecutive = 0
    while time.monotonic() < deadline:
        try:
            _sql("SELECT 1", timeout=5)
            consecutive += 1
            # The image starts a temporary server while initializing its data directory.
            if consecutive >= 3:
                return
        except BackupError:
            consecutive = 0
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    raise BackupError("ClickHouse did not become ready")


def _sqlite_snapshot(destination: Path) -> None:
    source = gaze.DATA / "auth" / "gaze.sqlite3"
    if not source.is_file():
        raise BackupError("Gaze account database is missing")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination)) as snapshot:
            def progress(_status: int, _remaining_pages: int, _total_pages: int) -> None:
                _remaining(1)

            original.backup(snapshot, pages=256, progress=progress, sleep=0.1)
            # SQLite invokes this callback while executing the integrity scan.
            def check_deadline() -> int:
                try:
                    _remaining(1)
                except BackupError:
                    return 1
                return 0

            snapshot.set_progress_handler(check_deadline, 1000)
            if snapshot.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("SQLite snapshot failed integrity check")


def _metadata() -> dict[str, object]:
    values = gaze.config()
    version = values.get("GAZE_VERSION")
    if not version:
        version = (gaze.ROOT / "deploy" / "VERSION").read_text().strip()
    return {
        "gaze_version": version,
        "sqlite_schema_version": SQLITE_VERSION,
        "clickhouse_schema_version": CLICKHOUSE_VERSION,
        "history_schema_version": HISTORY_VERSION,
        "backup_schedule": backup_schedule.settings(),
        "config": {key: value for key, value in values.items() if key not in {"INITIAL_PASSWORD", "CLICKHOUSE_PASSWORD"}},
    }


def create_managed_backup(destination: Path, *, kind: str = "manual") -> Path:
    try:
        with backup_state.file_lock(backup_state.state_dir() / ".backup.lock"):
            result = _create_managed_backup(destination)
            backup_state.record(kind, path=result)
            if kind == "automatic":
                try:
                    backup_state.rotate(backup_schedule.settings()["keep"])
                except (OSError, ValueError) as exc:
                    import sys
                    print(f"Backup verified; rotation failed: {exc}", file=sys.stderr)
            return result
    except BaseException as exc:
        backup_state.record(kind, error=str(exc) or type(exc).__name__)
        raise


def _create_managed_backup(destination: Path) -> Path:
    """Pause API writes, snapshot both stores, resume, then verify the archive."""
    if not gaze.COMPOSE.is_file() or not gaze.ENV.is_file():
        raise BackupError("Gaze is not installed")
    ensure_parquet_support()
    _database()
    originally = _services()
    started_clickhouse = False
    paused_api = False
    pause_started: float | None = None

    def pause() -> bool:
        nonlocal paused_api, pause_started
        if "api" in originally:
            pause_started = time.monotonic()
            # A stop can succeed even when the compose client times out.
            paused_api = True
            try:
                _compose("stop", "-t", "30", "api", timeout=45)
                if "api" in _services():
                    raise BackupError("API did not stop for snapshot")
            except BaseException:
                resume()
                raise
        return paused_api

    def snapshot(root: Path) -> None:
        nonlocal started_clickhouse
        token = _deadline.set(pause_started + MAX_PAUSE_SECONDS - RESUME_RESERVE_SECONDS
                              if pause_started is not None else None)
        try:
            if "clickhouse" not in _services():
                started_clickhouse = True
                _compose("up", "-d", "clickhouse", timeout=60)
            _wait_clickhouse()
            _sqlite_snapshot(root / "auth" / "gaze.sqlite3")
            _parquet_backup(root / "history" / "activity.parquet")
            (root / "config").mkdir()
            (root / "config" / "gaze.json").write_text(json.dumps(_metadata(), sort_keys=True), encoding="utf-8")
        finally:
            _deadline.reset(token)
            if started_clickhouse and "clickhouse" not in originally:
                _compose("stop", "clickhouse", timeout=15)

    def resume() -> None:
        if paused_api:
            token = _deadline.set(pause_started + MAX_PAUSE_SECONDS if pause_started is not None else None)
            try:
                _compose("up", "-d", "api", timeout=60)
                ok, detail = gaze.health(gaze.port(), timeout=_remaining(30))
                if not ok:
                    raise BackupError(f"API did not recover after snapshot: {detail}")
            except BackupError as exc:
                raise BackupError(f"Server unavailable after backup: {exc}") from exc
            finally:
                _deadline.reset(token)

    return create_backup(destination, snapshot=snapshot, metadata=_metadata(),
                         pause=pause, resume=resume)


def _restore_data(archive_root: Path, metadata: dict[str, object], *, preserve_port: int,
                  invalidate_sessions: bool) -> None:
    if _services() & {"api", "clickhouse"}:
        raise BackupError("Stop Gaze components before restoring data")
    if metadata.get("sqlite_schema_version") != SQLITE_VERSION or metadata.get("clickhouse_schema_version") != CLICKHOUSE_VERSION:
        raise BackupError("Backup data schema is incompatible with this Gaze installation")
    sqlite_source = archive_root / "auth" / "gaze.sqlite3"
    clickhouse_source = archive_root / "clickhouse" / "activity.zip"
    history = archive_root / "history" / "activity.parquet"
    if not sqlite_source.is_file() or not (clickhouse_source.is_file() or history.is_file()):
        raise BackupError("Backup is missing a database section")
    validate_config(metadata.get("config"))
    current = gaze.config()
    restored = dict(current)
    # Connection, image and cookie settings belong to the target installation.
    database = _database()
    if not history.is_file() and database != "gaze":
        raise BackupError("Legacy native backups require the gaze database")
    restored["API_PORT"] = str(preserve_port)
    restored.pop("INITIAL_PASSWORD", None)

    target = gaze.DATA / "auth" / "gaze.sqlite3"
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(target.name + ".restore-tmp")
    shutil.copyfile(sqlite_source, staging)
    with closing(sqlite3.connect(staging)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("Restored SQLite database failed integrity check")
        if invalidate_sessions:
            db.execute("UPDATE auth_sessions SET revoked_at=datetime('now') WHERE revoked_at IS NULL")
        db.commit()
    try:
        _compose("up", "-d", "clickhouse", timeout=60)
        _wait_clickhouse()
        if history.is_file():
            table = "_gaze_restore_" + uuid.uuid4().hex
            _sql(f"CREATE TABLE IF NOT EXISTS {database}.activity_intervals {TABLE_DEFINITION}")
            _sql(f"CREATE TABLE {database}.{table} {TABLE_DEFINITION}")
            try:
                columns = LEGACY_COLUMNS if metadata.get("history_schema_version") == 1 else COLUMNS
                _stream_sql(f"INSERT INTO {database}.{table} ({columns}) FORMAT Parquet", source=history)
                _sql(f"EXCHANGE TABLES {database}.activity_intervals AND {database}.{table}")
            finally:
                _sql(f"DROP TABLE IF EXISTS {database}.{table}", timeout=60)
        else:
            name = f"restore-{uuid.uuid4().hex}.zip"
            native = gaze.DATA / "clickhouse" / "backups" / name
            native.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clickhouse_source, native)
            try:
                _sql("DROP DATABASE IF EXISTS gaze", timeout=60)
                _sql(f"RESTORE DATABASE gaze FROM Disk('backups', '{name}')")
            finally:
                native.unlink(missing_ok=True)
        os.replace(staging, target)
    finally:
        try:
            _compose("stop", "clickhouse", timeout=45)
        finally:
            staging.unlink(missing_ok=True)
    gaze.save_config(restored)
    if "backup_schedule" in metadata:
        backup_schedule.restore_settings(metadata["backup_schedule"])


def restore_data_from_backup(path: Path, password: str | None = None, *, safety_backup: bool = True,
                             invalidate_sessions: bool = True) -> None:
    """Restore validated data while services are stopped; caller handles restart."""
    if safety_backup:
        raise BackupError("Use gaze restore for an insured restore")
    current_port = gaze.port()
    with inspect_backup(path, password) as archive:
        prepare_archive(archive)
        _restore_data(archive.root, archive.metadata, preserve_port=current_port,
                      invalidate_sessions=invalidate_sessions)


def backup(args: list[str]) -> Path | None:
    if args and args[0] == "schedule":
        backup_schedule.configure(args[1:])
        return
    if args == ["status"]:
        print(json.dumps({**backup_state.status(), "schedule": backup_schedule.settings()},
                         ensure_ascii=False, indent=2))
        return
    if args == ["run"]:
        if not backup_schedule.settings()["enabled"]:
            raise BackupError("Automatic backup is disabled")
        return create_managed_backup(backup_state.automatic_path(), kind="automatic")
    if len(args) > 1:
        raise BackupError("Usage: gaze backup [PATH] | status | schedule | run")
    destination = Path(args[0]) if args else gaze.DATA / "backups" / f"gaze-{time.time_ns()}.gazebak"
    target = create_managed_backup(destination)
    print(f"Verified backup: {target}")
    return target


def restore(args: list[str]) -> None:
    if len(args) != 1:
        raise BackupError("Usage: gaze restore PATH")
    source = Path(args[0])
    encrypted = is_encrypted_backup(source)
    if not encrypted:
        ensure_parquet_support()
    password = getpass.getpass("Legacy backup password: ") if encrypted else None
    with inspect_backup(source, password) as archive:
        prepare_archive(archive)
        if _database() != "gaze" and not (archive.root / "history/activity.parquet").is_file():
            raise BackupError("Legacy native backups require the gaze database")
        _restore_verified(archive)


def _restore_verified(archive) -> None:
    if input("This replaces the current account and history. Type RESTORE to continue: ").strip() != "RESTORE":
        print("Restore cancelled; Gaze was not changed.")
        return
    original_services = _services()
    originally_running = "api" in original_services
    old_port = gaze.port()
    with gaze.maintenance(originally_running) as marker:
        try:
            insurance = create_managed_backup(
                gaze.DATA / "backups" / f"pre-restore-{time.time_ns()}.gazebak", kind="restore")
        except BaseException:
            if originally_running:
                _compose("up", "-d", "api", timeout=90)
                healthy, detail = gaze.health(old_port, timeout=30)
                if not healthy:
                    raise BackupError(f"API did not recover after backup failure: {detail}")
            marker.unlink()
            raise
        try:
            _compose("stop", timeout=60)
            _restore_data(archive.root, archive.metadata, preserve_port=old_port, invalidate_sessions=True)
            _compose("up", "-d", timeout=90)
            ok, detail = gaze.health(old_port, timeout=30)
            if not ok:
                raise BackupError(f"Restored Gaze did not pass health checks: {detail}")
            if not originally_running:
                _compose("stop", "api", timeout=60)
            if "clickhouse" not in original_services:
                _compose("stop", "clickhouse", timeout=60)
        except Exception:
            _compose("stop", timeout=60)
            try:
                restore_data_from_backup(insurance, safety_backup=False,
                                         invalidate_sessions=False)
                if original_services:
                    _compose("up", "-d", *sorted(original_services), timeout=90)
                if originally_running:
                    healthy, detail = gaze.health(old_port, timeout=30)
                    if not healthy:
                        raise BackupError(f"Rollback did not pass health checks: {detail}")
            except Exception as rollback_exc:
                raise BackupError(f"Restore failed and rollback failed: {rollback_exc}; safety backup: {insurance}") from rollback_exc
            marker.unlink()
            raise
    print(f"Gaze restored and checked. Safety backup: {insurance}")
