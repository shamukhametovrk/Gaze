from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

import pytest

from deploy.backup import BackupError, _create_legacy_backup as create_backup, inspect_backup


def _snapshot(root: Path) -> None:
    db = root / "sqlite" / "gaze.sqlite3"
    db.parent.mkdir()
    conn = sqlite3.connect(db)
    try:
        conn.execute("CREATE TABLE owner_account (id INTEGER PRIMARY KEY, secret TEXT)")
        conn.execute("INSERT INTO owner_account VALUES (1, 'private-account-marker')")
        conn.commit()
    finally:
        conn.close()
    ch = root / "clickhouse" / "backup"
    ch.mkdir(parents=True)
    with zipfile.ZipFile(ch / "snapshot.zip", "w") as archive:
        archive.writestr("metadata.txt", "native clickhouse backup marker")


def test_backup_encrypted_and_readable(tmp_path: Path) -> None:
    destination = tmp_path / "instance.gaze"
    order: list[str] = []

    def snapshot(root: Path) -> None:
        order.append("snapshot")
        _snapshot(root)

    result = create_backup(destination, "a sufficiently long backup password", snapshot=snapshot,
                           metadata={"gaze_version": "test", "sqlite_schema_version": 1, "clickhouse_schema_version": 1},
                           pause=lambda: order.append("pause") or True,
                           resume=lambda: order.append("resume"))
    order.append("returned")
    assert result == destination
    assert order == ["pause", "snapshot", "resume", "returned"]
    assert b"private-account-marker" not in destination.read_bytes()
    with inspect_backup(destination, "a sufficiently long backup password") as backup:
        assert backup.metadata["gaze_version"] == "test"
        assert (backup.root / "sqlite" / "gaze.sqlite3").is_file()
        assert (backup.root / "clickhouse" / "backup" / "snapshot.zip").is_file()


def test_bad_password_and_tampering_are_rejected(tmp_path: Path) -> None:
    destination = create_backup(tmp_path / "backup", "a sufficiently long backup password",
                                snapshot=_snapshot, metadata={"gaze_version": "test", "sqlite_schema_version": 1,
                                                              "clickhouse_schema_version": 1})
    with pytest.raises(BackupError):
        inspect_backup(destination, "an entirely wrong backup password")
    raw = bytearray(destination.read_bytes())
    raw[-1] ^= 0x40
    destination.write_bytes(raw)
    with pytest.raises(BackupError):
        inspect_backup(destination, "a sufficiently long backup password")


def test_password_policy_checked_before_pause(tmp_path: Path) -> None:
    called = False

    def pause() -> bool:
        nonlocal called
        called = True
        return True

    with pytest.raises(BackupError):
        create_backup(tmp_path / "backup", "short", snapshot=_snapshot, metadata={}, pause=pause)
    assert called is False


def test_snapshot_failure_resumes_running_service(tmp_path: Path) -> None:
    calls: list[str] = []

    def fail(_: Path) -> None:
        calls.append("snapshot")
        raise RuntimeError("failed")

    with pytest.raises(RuntimeError):
        create_backup(tmp_path / "backup", "a sufficiently long backup password", snapshot=fail,
                      metadata={"gaze_version": "test", "sqlite_schema_version": 1,
                                "clickhouse_schema_version": 1},
                      pause=lambda: calls.append("pause") or True,
                      resume=lambda: calls.append("resume"))
    assert calls == ["pause", "snapshot", "resume"]
    assert not list(tmp_path.glob("*.tmp"))
