"""Coordinate consistent SQLite and ClickHouse backups for the Gaze CLI."""

from __future__ import annotations

import getpass
import json
import os
import shutil
import sqlite3
import subprocess
import time
import uuid
from contextlib import closing
from pathlib import Path

from deploy import gaze
from deploy.backup import BackupError, create_backup, inspect_backup

SCHEMA_VERSION = 1
PAUSE_SECONDS = 120


def _services() -> set[str]:
    result = gaze.compose("ps", "--status", "running", "--services", check=False)
    if result.returncode:
        raise BackupError((result.stderr or result.stdout).strip() or "Cannot inspect services")
    return set(result.stdout.split())


def _compose(*args: str, timeout: int = 150) -> subprocess.CompletedProcess[str]:
    command = ["docker", "compose", "--project-name", "gaze", "--project-directory", str(gaze.ROOT),
               "-f", str(gaze.COMPOSE), "--env-file", str(gaze.ENV), *args]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackupError(f"Docker Compose operation failed: {exc}") from exc
    if result.returncode:
        raise BackupError((result.stderr or result.stdout).strip() or "Docker Compose operation failed")
    return result


def _sql(query: str, *, timeout: int = PAUSE_SECONDS) -> None:
    # The password is expanded inside the container; it is absent from host argv.
    _compose("exec", "-T", "clickhouse", "sh", "-c",
             'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query "$1"',
             "gaze-backup", query, timeout=timeout)


def _wait_clickhouse() -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            _sql("SELECT 1", timeout=5)
            return
        except BackupError:
            time.sleep(1)
    raise BackupError("ClickHouse did not become ready")


def _sqlite_snapshot(destination: Path) -> None:
    source = gaze.DATA / "auth" / "gaze.sqlite3"
    if not source.is_file():
        raise BackupError("Gaze account database is missing")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination)) as snapshot:
            original.backup(snapshot)
            if snapshot.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("SQLite snapshot failed integrity check")


def _native_backup(destination: Path) -> None:
    name = f"gaze-{uuid.uuid4().hex}.zip"
    native = gaze.DATA / "clickhouse" / "backups" / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        _sql(f"BACKUP DATABASE gaze TO Disk('backups', '{name}')")
        if not native.is_file():
            raise BackupError("ClickHouse did not create its backup file")
        shutil.copyfile(native, destination)
    finally:
        native.unlink(missing_ok=True)


def _metadata() -> dict[str, object]:
    values = gaze.config()
    version = values.get("GAZE_VERSION")
    if not version:
        version = (gaze.ROOT / "deploy" / "VERSION").read_text().strip()
    return {
        "gaze_version": version,
        "sqlite_schema_version": SCHEMA_VERSION,
        "clickhouse_schema_version": SCHEMA_VERSION,
        "config": {key: value for key, value in values.items() if key != "INITIAL_PASSWORD"},
    }


def create_managed_backup(destination: Path, password: str) -> Path:
    """Pause API writes, snapshot both stores, resume, then encrypt and verify."""
    if not gaze.COMPOSE.is_file() or not gaze.ENV.is_file():
        raise BackupError("Gaze is not installed")
    originally = _services()
    started_clickhouse = False
    paused_api = False

    def pause() -> bool:
        nonlocal paused_api
        if "api" in originally:
            _compose("stop", "-t", "30", "api", timeout=45)
            if "api" in _services():
                raise BackupError("API did not stop for snapshot")
            paused_api = True
        return paused_api

    def snapshot(root: Path) -> None:
        nonlocal started_clickhouse
        try:
            if "clickhouse" not in _services():
                _compose("up", "-d", "clickhouse", timeout=60)
                started_clickhouse = True
            _wait_clickhouse()
            _sqlite_snapshot(root / "auth" / "gaze.sqlite3")
            _native_backup(root / "clickhouse" / "activity.zip")
            (root / "config").mkdir()
            (root / "config" / "gaze.json").write_text(json.dumps(_metadata(), sort_keys=True), encoding="utf-8")
        finally:
            if started_clickhouse and "clickhouse" not in originally:
                _compose("stop", "clickhouse", timeout=45)

    def resume() -> None:
        if paused_api:
            _compose("up", "-d", "api", timeout=90)
            ok, detail = gaze.health(gaze.port(), timeout=30)
            if not ok:
                raise BackupError(f"API did not recover after snapshot: {detail}")

    return create_backup(destination, password, snapshot=snapshot, metadata=_metadata(),
                         pause=pause, resume=resume)


def _restore_data(archive_root: Path, metadata: dict[str, object], *, preserve_port: int,
                  invalidate_sessions: bool) -> None:
    if _services() & {"api", "clickhouse"}:
        raise BackupError("Stop Gaze components before restoring data")
    if metadata.get("sqlite_schema_version") != SCHEMA_VERSION or metadata.get("clickhouse_schema_version") != SCHEMA_VERSION:
        raise BackupError("Backup data schema is incompatible with this Gaze installation")
    sqlite_source = archive_root / "auth" / "gaze.sqlite3"
    clickhouse_source = archive_root / "clickhouse" / "activity.zip"
    if not sqlite_source.is_file() or not clickhouse_source.is_file():
        raise BackupError("Backup is missing a database section")
    values = metadata.get("config")
    if not isinstance(values, dict):
        raise BackupError("Backup configuration is missing")
    current = gaze.config()
    restored = {str(key): str(value) for key, value in values.items()}
    # The target installation owns local paths and ClickHouse credentials. Native
    # DATABASE backups contain tables, not the server's user configuration.
    local_keys = ("GAZE_DATA_DIR", "GAZE_ENV_FILE", "GAZE_AUTH_STORAGE",
                  "GAZE_CLICKHOUSE_STORAGE", "CLICKHOUSE_DB", "CLICKHOUSE_USER",
                  "CLICKHOUSE_PASSWORD")
    restored.update({key: current[key] for key in local_keys if key in current})
    # A data restore must not silently downgrade the maintenance-aware API.
    for key in ("GAZE_API_IMAGE", "CLICKHOUSE_IMAGE", "GAZE_VERSION", "GAZE_SCHEMA_VERSION"):
        if key in current:
            restored[key] = current[key]
        else:
            restored.pop(key, None)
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
    os.replace(staging, target)

    name = f"restore-{uuid.uuid4().hex}.zip"
    native = gaze.DATA / "clickhouse" / "backups" / name
    native.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(clickhouse_source, native)
    try:
        _compose("up", "-d", "clickhouse", timeout=60)
        _wait_clickhouse()
        _sql("DROP DATABASE IF EXISTS gaze", timeout=60)
        _sql(f"RESTORE DATABASE gaze FROM Disk('backups', '{name}')")
    finally:
        try:
            _compose("stop", "clickhouse", timeout=45)
        finally:
            native.unlink(missing_ok=True)
    gaze.save_config(restored)


def restore_data_from_backup(path: Path, password: str, *, safety_backup: bool = True,
                             invalidate_sessions: bool = True) -> None:
    """Restore validated data while services are stopped; caller handles restart."""
    if safety_backup:
        raise BackupError("Use gaze restore for an insured restore")
    current_port = gaze.port()
    with inspect_backup(path, password) as archive:
        _restore_data(archive.root, archive.metadata, preserve_port=current_port,
                      invalidate_sessions=invalidate_sessions)


def backup(args: list[str]) -> Path:
    if len(args) > 1:
        raise BackupError("Usage: gaze backup [PATH]")
    destination = Path(args[0]) if args else gaze.DATA / "backups" / f"gaze-{int(time.time())}.gazebak"
    password = getpass.getpass("Backup password: ")
    if not 15 <= len(password) <= 128:
        raise BackupError("Backup password must contain 15 to 128 Unicode code points")
    target = create_managed_backup(destination, password)
    print(f"Verified encrypted backup: {target}")
    return target


def restore(args: list[str]) -> None:
    if len(args) != 1:
        raise BackupError("Usage: gaze restore PATH")
    source = Path(args[0])
    password = getpass.getpass("Backup password: ")
    with inspect_backup(source, password) as archive:
        if archive.metadata.get("sqlite_schema_version") != SCHEMA_VERSION or archive.metadata.get("clickhouse_schema_version") != SCHEMA_VERSION:
            raise BackupError("Backup data schema is incompatible with this Gaze installation")
    if input("This replaces the current account and history. Type RESTORE to continue: ").strip() != "RESTORE":
        print("Restore cancelled; Gaze was not changed.")
        return
    insurance_password = getpass.getpass("Password for the safety backup: ")
    originally_running = "api" in _services()
    old_port = gaze.port()
    with gaze.maintenance(originally_running) as marker:
        try:
            insurance = create_managed_backup(
                gaze.DATA / "backups" / f"pre-restore-{int(time.time())}.gazebak", insurance_password)
        except BaseException:
            if originally_running:
                _compose("up", "-d", "api", timeout=90)
            marker.unlink()
            raise
        try:
            _compose("stop", timeout=60)
            restore_data_from_backup(source, password, safety_backup=False)
            _compose("up", "-d", timeout=90)
            ok, detail = gaze.health(old_port, timeout=30)
            if not ok:
                raise BackupError(f"Restored Gaze did not pass health checks: {detail}")
            if not originally_running:
                _compose("stop", timeout=60)
        except Exception:
            _compose("stop", timeout=60)
            try:
                restore_data_from_backup(insurance, insurance_password, safety_backup=False,
                                         invalidate_sessions=False)
                if originally_running:
                    _compose("up", "-d", timeout=90)
                    healthy, detail = gaze.health(old_port, timeout=30)
                    if not healthy:
                        raise BackupError(f"Rollback did not pass health checks: {detail}")
            except Exception as rollback_exc:
                raise BackupError(f"Restore failed and rollback failed: {rollback_exc}; safety backup: {insurance}") from rollback_exc
            marker.unlink()
            raise
    print(f"Gaze restored and checked. Safety backup: {insurance}")
