import hashlib
import json
import sqlite3
import zipfile
from contextlib import closing
from pathlib import PurePosixPath

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from deploy import backup, backup_history, backup_migrations, backup_schedule, backup_state, gaze
from backend.app.auth_models import AuthStore, hash_token


def snapshot(root):
    database = root / "auth/gaze.sqlite3"
    database.parent.mkdir(parents=True)
    store = AuthStore(str(database))
    store.initialize("isolated correct horse")
    store.create_session("session", hash_token("token"), "windows_agent",
                         "00000000-0000-0000-0000-000000000001", "2026-01-01T00:00:00Z")
    history = root / "history/activity.parquet"
    history.parent.mkdir()
    pq.write_table(pa.table({name: pa.array([], type=pa.timestamp('us', tz='UTC') if name.endswith('_at') else pa.string()) for name in backup_history.FIELDS}), history)


def metadata(version=3):
    return {"gaze_version": "test", "sqlite_schema_version": version,
            "clickhouse_schema_version": 1, "history_schema_version": 1, "config": {"API_PORT": "8000"}}


def test_plain_backup_is_verified_and_source_is_unchanged(tmp_path):
    path = backup.create_backup(tmp_path / "new.gazebak", snapshot=snapshot, metadata=metadata())
    assert not backup.is_encrypted_backup(path)
    original = hashlib.sha256(path.read_bytes()).digest()
    with backup.inspect_backup(path) as archive:
        backup_migrations.prepare_archive(archive)
        assert backup_history.validate_history(archive.root / "history/activity.parquet", 1) == 0
    assert hashlib.sha256(path.read_bytes()).digest() == original


def test_invalid_parquet_and_schema_are_rejected(tmp_path):
    path = tmp_path / "bad.parquet"
    path.write_bytes(b"PAR1broken")
    with pytest.raises(backup.BackupError, match="unreadable"):
        backup_history.validate_history(path, 1)
    with pytest.raises(backup.BackupError, match="schema version"):
        backup_history.validate_history(path, 99)


@pytest.mark.parametrize("key", ["sqlite_schema_version", "clickhouse_schema_version"])
def test_future_schema_is_rejected_without_changing_archive(tmp_path, key):
    values = metadata()
    values[key] = 999
    path = backup.create_backup(tmp_path / "future.gazebak", snapshot=snapshot, metadata=values)
    original = path.read_bytes()
    with backup.inspect_backup(path) as archive:
        with pytest.raises(backup.BackupError, match="Unsupported"):
            backup_migrations.prepare_archive(archive)
    assert path.read_bytes() == original


def test_tampered_plain_archive_is_rejected(tmp_path):
    path = backup.create_backup(tmp_path / "new.gazebak", snapshot=snapshot, metadata=metadata())
    with zipfile.ZipFile(path) as source:
        files = {name: source.read(name) for name in source.namelist()}
    files["auth/gaze.sqlite3"] += b"tampered"
    with zipfile.ZipFile(path, "w") as target:
        for name, value in files.items():
            target.writestr(name, value)
    with pytest.raises(backup.BackupError, match="integrity check"):
        backup.inspect_backup(path)


def test_existing_destination_is_never_replaced(tmp_path):
    destination = tmp_path / "gaze.sqlite3"
    destination.write_bytes(b"live data")
    with pytest.raises(backup.BackupError, match="already exists"):
        backup.create_backup(destination, snapshot=snapshot, metadata=metadata())
    assert destination.read_bytes() == b"live data"


def test_invalid_config_is_rejected_before_restore(tmp_path):
    values = metadata()
    values["config"]["COOKIE_SECURE"] = "true\nGAZE_API_IMAGE=evil"
    path = backup.create_backup(tmp_path / "bad-config.gazebak", snapshot=snapshot, metadata=values)
    with backup.inspect_backup(path) as archive:
        with pytest.raises(backup.BackupError, match="invalid entries"):
            backup_migrations.prepare_archive(archive)


def test_legacy_migration_is_ordered_and_failure_leaves_source_unchanged(tmp_path, monkeypatch):
    path = backup.create_backup(tmp_path / "old.gazebak", snapshot=snapshot, metadata=metadata(1))
    original = path.read_bytes()
    with backup.inspect_backup(path) as archive:
        backup_migrations.prepare_archive(archive)
        assert archive.metadata["sqlite_schema_version"] == 3
        with closing(sqlite3.connect(archive.root / "auth/gaze.sqlite3")) as db:
            assert db.execute("SELECT name FROM collectors").fetchone()[0] == "Windows 1"
            assert db.execute("SELECT 1 FROM sqlite_master WHERE name='idx_auth_sessions_collector'").fetchone()
    monkeypatch.setitem(backup_migrations.SQLITE_MIGRATIONS, 2,
                        lambda db: (_ for _ in ()).throw(RuntimeError("migration failed")))
    with backup.inspect_backup(path) as archive:
        with pytest.raises(backup.BackupError, match="migration failed"):
            backup_migrations.prepare_archive(archive)
    assert path.read_bytes() == original


def test_encrypted_legacy_archive_migrates_without_changing_original(tmp_path):
    def legacy_snapshot(root):
        snapshot(root)
        (root / "history/activity.parquet").unlink()
        (root / "history").rmdir()
        native = root / "clickhouse/activity.zip"
        native.parent.mkdir()
        with zipfile.ZipFile(native, "w") as archive:
            archive.writestr("metadata.txt", "legacy")

    password = "legacy backup password"
    path = backup._create_legacy_backup(tmp_path / "legacy.gazebak", password,
                                        snapshot=legacy_snapshot, metadata=metadata(1))
    original = path.read_bytes()
    with pytest.raises(backup.BackupError):
        backup.inspect_backup(path, "incorrect password")
    with backup.inspect_backup(path, password) as archive:
        backup_migrations.prepare_archive(archive)
        assert archive.metadata["sqlite_schema_version"] == 3
        assert (archive.root / "clickhouse/activity.zip").is_file()
    assert path.read_bytes() == original


def test_journal_rotation_and_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "DATA", tmp_path / "data")
    monkeypatch.setattr(gaze, "CONFIG", tmp_path / "config")
    with backup_state.file_lock(backup_state.state_dir() / ".backup.lock"):
        with pytest.raises(backup.BackupError):
            with backup_state.file_lock(backup_state.state_dir() / ".backup.lock"):
                pass
    directory = gaze.DATA / "backups/automatic"
    directory.mkdir(parents=True)
    paths = []
    for i in range(8):
        path = directory / f"auto-20260101T030000{i:06d}Z-{i:032x}.gazebak"
        path.write_text("verified")
        paths.append(path)
        backup_state.record("automatic", path=path)
    manual = directory / "manual.gazebak"
    manual.write_text("manual")
    success = backup_state.status()["last_success"]
    backup_state.record("automatic", error="failed")
    assert backup_state.status()["last_success"] == success
    backup_state.rotate(7)
    assert not paths[0].exists() and all(p.exists() for p in paths[1:]) and manual.exists()
    entries = [json.loads(line) for line in (backup_state.state_dir() / "backup-journal.jsonl").read_text().splitlines()]
    assert len(entries) == 9


def test_schedule_enable_disable_and_validation(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "CONFIG", tmp_path / "config")
    monkeypatch.setattr(gaze, "COMMAND", PurePosixPath("/usr/local/bin/gaze"))
    monkeypatch.setattr(backup_schedule, "UNIT_DIR", tmp_path / "units")
    calls = []
    monkeypatch.setattr(backup_schedule, "_systemctl", lambda *args: calls.append(args))
    assert not backup_schedule.settings()["enabled"]
    backup_schedule.configure(["enable"])
    assert backup_schedule.settings() == {"enabled": True, "time": "03:00", "timezone": "local", "keep": 7}
    timer = tmp_path / "units/gaze-backup.timer"
    assert "OnCalendar=*-*-* 03:00:00\n" in timer.read_text()
    assert f'ExecStart="{gaze.COMMAND}" backup run' in (tmp_path / "units/gaze-backup.service").read_text()
    backup_schedule.configure(["enable", "04:15", "local", "2"])
    assert backup_schedule.settings() == {"enabled": True, "time": "04:15", "timezone": "local", "keep": 2}
    assert "OnCalendar=*-*-* 04:15:00\n" in timer.read_text()
    backup_schedule.configure(["disable"])
    assert not backup_schedule.settings()["enabled"]
    assert ("disable", "--now", "gaze-backup.timer") in calls
    with pytest.raises(backup.BackupError):
        backup_schedule.configure(["enable", "25:00"])
    with pytest.raises(backup.BackupError):
        backup_schedule.configure(["enable", "03:00", "../etc"])


def test_schedule_failure_restores_previous_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "CONFIG", tmp_path / "config")
    monkeypatch.setattr(gaze, "COMMAND", tmp_path / "bin/gaze")
    monkeypatch.setattr(backup_schedule, "UNIT_DIR", tmp_path / "units")
    def systemctl(*args):
        if args[0] == "enable":
            raise backup.BackupError("systemd failure")
    monkeypatch.setattr(backup_schedule, "_systemctl", systemctl)
    with pytest.raises(backup.BackupError, match="systemd failure"):
        backup_schedule.configure(["enable"])
    assert not backup_schedule.settings()["enabled"]
    assert not (tmp_path / "units/gaze-backup.timer").exists()
    assert not (tmp_path / "units/gaze-backup.service").exists()

@pytest.mark.parametrize("fault", ["uuid", "timestamp", "order"])
def test_history_rejects_unusable_data_before_restore(tmp_path, fault):
    path = tmp_path / "activity.parquet"
    values = {name: ["example"] for name in backup_history.FIELDS}
    values["collector_id"] = ["00000000-0000-0000-0000-000000000001"]
    values["interval_id"] = ["bad"] if fault == "uuid" else values["collector_id"]
    for name in ("started_at", "ended_at", "received_at"):
        values[name] = pa.array([1 if name == "started_at" else 2], type=pa.timestamp("us", tz="UTC"))
    if fault == "timestamp":
        values["received_at"] = ["not a timestamp"]
    if fault == "order":
        values["ended_at"] = values["started_at"]
    pq.write_table(pa.table(values), path)
    with pytest.raises(backup.BackupError, match="Invalid history"):
        backup_history.validate_history(path, 1)

def test_history_revision_column_is_required_and_unsigned_for_schema_two(tmp_path):
    path = tmp_path / "activity.parquet"
    fields = {name: pa.array([], type=pa.timestamp("us", tz="UTC") if name.endswith("_at") else pa.string())
              for name in backup_history.FIELDS}
    pq.write_table(pa.table(fields), path)
    assert backup_history.validate_history(path, 1) == 0
    with pytest.raises(backup.BackupError, match="columns"):
        backup_history.validate_history(path, 2)
    for dtype in (pa.int64(), pa.uint64()):
        pq.write_table(pa.table({**fields, "revision": pa.array([], type=dtype)}), path)
        if dtype == pa.int64():
            with pytest.raises(backup.BackupError, match="revision"):
                backup_history.validate_history(path, 2)
        else:
            assert backup_history.validate_history(path, 2) == 0
