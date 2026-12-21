"""Regression checks for backup retention and schedule recovery."""

import pytest
from contextlib import nullcontext

from deploy import backup, backup_cli, backup_schedule, backup_state, gaze
from test_backup_v2 import metadata, snapshot


def test_rotation_preserves_unrecorded_and_nonautomatic_files(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "DATA", tmp_path)
    monkeypatch.setattr(gaze, "CONFIG", tmp_path / "config")
    directory = tmp_path / "backups/automatic"
    directory.mkdir(parents=True)
    paths = [directory / f"auto-20260101T030000{i:06d}Z-{i:032x}.gazebak" for i in range(4)]
    for path in paths:
        path.write_bytes(b"backup")
    backup_state.record("automatic", path=paths[0])
    backup_state.record("automatic", path=paths[1])
    backup_state.record("manual", path=paths[2])
    backup_state.record("automatic", path=paths[3], error="verification failed")
    backup_state.rotate(1)
    assert not paths[0].exists()
    assert all(path.exists() for path in paths[1:])


def test_failed_automatic_backup_does_not_rotate(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "DATA", tmp_path)
    monkeypatch.setattr(backup_cli, "_create_managed_backup", lambda _: fail_backup())
    monkeypatch.setattr(backup_state, "rotate", lambda _: pytest.fail("rotation after failure"))
    with pytest.raises(backup.BackupError, match="verification failed"):
        backup_cli.create_managed_backup(tmp_path / "new.gazebak", kind="automatic")
    assert backup_state.status()["last_attempt"]["result"] == "failed"
    assert backup_state.status()["last_success"] is None


def test_rotation_failure_preserves_successful_backup_status(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "DATA", tmp_path)
    target = tmp_path / "verified.gazebak"
    monkeypatch.setattr(backup_cli, "_create_managed_backup", lambda _: target)
    monkeypatch.setattr(backup_state, "rotate", lambda _: (_ for _ in ()).throw(OSError("denied")))
    assert backup_cli.create_managed_backup(target, kind="automatic") == target
    assert backup_state.status()["last_attempt"]["result"] == "success"


def test_custom_schedule_directory_and_snapshot(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "CONFIG", tmp_path / "config")
    monkeypatch.setattr(gaze, "DATA", tmp_path / "data")
    monkeypatch.setattr(gaze, "COMMAND", tmp_path / "bin/gaze")
    monkeypatch.setattr(backup_schedule, "UNIT_DIR", tmp_path / "units")
    monkeypatch.setattr(backup_schedule, "_systemctl", lambda *args: None)
    directory = tmp_path / "external"
    backup_schedule.configure(["enable", "04:15", "local", "2", str(directory)])
    saved = backup_schedule.settings()
    assert backup_state.automatic_path().parent == directory
    backup_schedule.configure(["disable"])
    backup_schedule.restore_settings(saved)
    assert backup_schedule.settings() == saved


def fail_backup():
    raise backup.BackupError("verification failed")


def test_schedule_restart_failure_restores_enabled_units(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "CONFIG", tmp_path / "config")
    monkeypatch.setattr(gaze, "COMMAND", tmp_path / "bin/gaze")
    units = tmp_path / "units"
    monkeypatch.setattr(backup_schedule, "UNIT_DIR", units)
    monkeypatch.setattr(backup_schedule, "_systemctl", lambda *args: None)
    backup_schedule.configure(["enable", "04:15", "local", "2"])
    previous = {p.name: p.read_bytes() for p in units.iterdir()}
    calls = []

    def systemctl(*args):
        calls.append(args)
        if args[0] == "restart" and len(calls) == 3:
            raise backup.BackupError("restart failed")

    monkeypatch.setattr(backup_schedule, "_systemctl", systemctl)
    with pytest.raises(backup.BackupError, match="restart failed"):
        backup_schedule.configure(["enable", "05:30", "local", "3"])
    assert backup_schedule.settings() == {"enabled": True, "time": "04:15", "timezone": "local", "keep": 2}
    assert {p.name: p.read_bytes() for p in units.iterdir()} == previous
    assert calls[-1] == ("restart", backup_schedule.TIMER)


def test_restore_uses_verified_archive_if_source_changes_at_confirmation(monkeypatch, tmp_path):
    monkeypatch.setattr(gaze, "config", lambda: {})
    source = backup.create_backup(tmp_path / "source.gazebak", snapshot=snapshot, metadata=metadata())
    monkeypatch.setattr(backup_cli, "ensure_parquet_support", lambda: None)
    monkeypatch.setattr(backup_cli, "_services", lambda: {"api", "clickhouse"})
    monkeypatch.setattr(gaze, "DATA", tmp_path)
    monkeypatch.setattr(gaze, "port", lambda: 8000)
    monkeypatch.setattr(gaze, "maintenance", lambda _: nullcontext(tmp_path / "marker"))
    monkeypatch.setattr(gaze, "health", lambda *a, **k: (True, ""))
    monkeypatch.setattr(backup_cli, "create_managed_backup", lambda *a, **k: tmp_path / "insurance")
    monkeypatch.setattr(backup_cli, "_compose", lambda *a, **k: None)
    restored = []

    def confirm(_):
        source.write_bytes(b"replaced after verification")
        return "RESTORE"

    def restore_data(root, values, **kwargs):
        restored.append((root / "auth/gaze.sqlite3").read_bytes()[:16])

    monkeypatch.setattr("builtins.input", confirm)
    monkeypatch.setattr(backup_cli, "_restore_data", restore_data)
    backup_cli.restore([str(source)])
    assert restored == [b"SQLite format 3\x00"]


def test_restore_preserves_clickhouse_only_running_state(monkeypatch, tmp_path):
    monkeypatch.setattr(backup_cli, "_services", lambda: {"clickhouse"})
    monkeypatch.setattr(gaze, "DATA", tmp_path)
    monkeypatch.setattr(gaze, "port", lambda: 8000)
    monkeypatch.setattr(gaze, "maintenance", lambda _: nullcontext(tmp_path / "marker"))
    monkeypatch.setattr(gaze, "health", lambda *a, **k: (True, ""))
    monkeypatch.setattr(backup_cli, "create_managed_backup", lambda *a, **k: tmp_path / "insurance")
    monkeypatch.setattr(backup_cli, "_restore_data", lambda *a, **k: None)
    monkeypatch.setattr("builtins.input", lambda _: "RESTORE")
    calls = []
    monkeypatch.setattr(backup_cli, "_compose", lambda *a, **k: calls.append(a))
    archive = type("Archive", (), {"root": tmp_path, "metadata": {}})()
    backup_cli._restore_verified(archive)
    assert ("stop", "api") in calls
    assert ("stop", "clickhouse") not in calls

@pytest.mark.parametrize("versioned", ["0", "1"])
def test_history_export_uses_configured_database(monkeypatch, tmp_path, versioned):
    monkeypatch.setattr(backup_cli, "_sql", lambda query: versioned)
    statements = []
    monkeypatch.setattr(backup_cli, "_stream_sql", lambda sql, **kwargs: statements.append(sql))
    monkeypatch.setattr(gaze, "config", lambda: {"CLICKHOUSE_DB": "gaze_test"})
    backup_cli._parquet_backup(tmp_path / "history")
    assert "FROM gaze_test.activity_intervals FINAL" in statements[0]
    assert ("toUInt64(0) AS revision" in statements[0]) == (versioned == "0")
    assert "revision DESC LIMIT 1 BY interval_id" in statements[0]
    monkeypatch.setattr(gaze, "config", lambda: {"CLICKHOUSE_DB": "bad.name"})
    with pytest.raises(backup.BackupError, match="database name"):
        backup_cli._parquet_backup(tmp_path / "history")
    assert len(statements) == 1
