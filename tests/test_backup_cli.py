"""Checks for service-state handling around a managed snapshot."""

from __future__ import annotations

import sqlite3
import subprocess
import zipfile
from contextlib import closing, nullcontext
from types import SimpleNamespace

import pytest

from deploy import backup_cli
from deploy.backup import _create_legacy_backup as create_backup
from deploy.backup_history import VERSIONED_FIELDS


def _environment(monkeypatch, tmp_path):
    root = tmp_path / "app"
    config = tmp_path / "config"
    data = tmp_path / "data"
    root.mkdir()
    config.mkdir()
    data.mkdir()
    (root / "docker-compose.yml").write_text("services: {}\n")
    (config / "gaze.env").write_text("API_PORT=18080\nGAZE_VERSION=0.4.0\n")
    monkeypatch.setattr(backup_cli.gaze, "COMPOSE", root / "docker-compose.yml")
    monkeypatch.setattr(backup_cli.gaze, "ENV", config / "gaze.env")
    monkeypatch.setattr(backup_cli.gaze, "DATA", data)
    monkeypatch.setattr(backup_cli.gaze, "config", lambda: {"API_PORT": "18080", "GAZE_VERSION": "0.4.0"})
    monkeypatch.setattr(backup_cli.gaze, "port", lambda: 18080)
    monkeypatch.setattr(backup_cli.gaze, "health", lambda *_args, **_kwargs: (True, ""))
    return data


def _snapshots(monkeypatch):
    def sqlite_snapshot(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE owner_account (id INTEGER)")

    def native_backup(path):
        import pyarrow as pa
        import pyarrow.parquet as pq
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table({name: pa.array([], type=pa.uint64() if name == 'revision' else pa.timestamp('us', tz='UTC') if name.endswith('_at') else pa.string()) for name in VERSIONED_FIELDS}), path)

    monkeypatch.setattr(backup_cli, "_sqlite_snapshot", sqlite_snapshot)
    monkeypatch.setattr(backup_cli, "_parquet_backup", native_backup)
    monkeypatch.setattr(backup_cli, "_wait_clickhouse", lambda: None)


def test_running_api_resumes_before_encryption(monkeypatch, tmp_path):
    _environment(monkeypatch, tmp_path)
    _snapshots(monkeypatch)
    services = {"api", "clickhouse"}
    calls = []

    def compose(*args, **_kwargs):
        calls.append(args)
        if args[:1] == ("stop",):
            services.difference_update(args[2:] if "-t" in args else args[1:])
        elif args[:2] == ("up", "-d"):
            services.update(args[2:])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(backup_cli, "_services", lambda: set(services))
    monkeypatch.setattr(backup_cli, "_compose", compose)
    result = backup_cli.create_managed_backup(tmp_path / "saved.gazebak")
    assert result.is_file()
    assert ("stop", "-t", "30", "api") in calls
    assert ("up", "-d", "api") in calls
    assert services == {"api", "clickhouse"}


def test_failed_snapshot_restarts_api(monkeypatch, tmp_path):
    _environment(monkeypatch, tmp_path)
    _snapshots(monkeypatch)
    services = {"api", "clickhouse"}

    def compose(*args, **_kwargs):
        if args[:1] == ("stop",):
            services.discard("api")
        elif args[:2] == ("up", "-d"):
            services.add("api")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(backup_cli, "_services", lambda: set(services))
    monkeypatch.setattr(backup_cli, "_compose", compose)
    monkeypatch.setattr(backup_cli, "_parquet_backup", lambda _: (_ for _ in ()).throw(RuntimeError("snapshot failed")))
    with pytest.raises(RuntimeError, match="snapshot failed"):
        backup_cli.create_managed_backup(tmp_path / "failed.gazebak")
    assert "api" in services
    assert not (tmp_path / "failed.gazebak").exists()


@pytest.mark.parametrize("initial", [set(), {"clickhouse"}])
def test_backup_preserves_stopped_services(monkeypatch, tmp_path, initial):
    _environment(monkeypatch, tmp_path)
    _snapshots(monkeypatch)
    services = set(initial)
    calls = []

    def compose(*args, **_kwargs):
        calls.append(args)
        if args[:2] == ("up", "-d"):
            services.update(args[2:])
        elif args[:1] == ("stop",):
            services.difference_update(args[1:])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(backup_cli, "_services", lambda: set(services))
    monkeypatch.setattr(backup_cli, "_compose", compose)
    backup_cli.create_managed_backup(tmp_path / "saved.gazebak")
    assert services == initial
    assert not any("api" in call for call in calls)


def test_restore_preserves_local_port_and_revokes_sessions(monkeypatch, tmp_path):
    data = _environment(monkeypatch, tmp_path)
    current = {
        "API_PORT": "18080", "GAZE_DATA_DIR": str(data),
        "GAZE_AUTH_STORAGE": str(data / "auth"),
        "GAZE_CLICKHOUSE_STORAGE": str(data / "clickhouse"),
        "CLICKHOUSE_PASSWORD": "current-internal-password",
        "COOKIE_SECURE": "true", "COOKIE_PATH": "/api",
        "GAZE_API_IMAGE": "local-api", "CLICKHOUSE_IMAGE": "local-clickhouse",
        "GAZE_VERSION": "0.5.0", "GAZE_SCHEMA_VERSION": "1",
    }
    saved_config = []
    monkeypatch.setattr(backup_cli.gaze, "config", lambda: dict(current))
    monkeypatch.setattr(backup_cli.gaze, "save_config", lambda values: saved_config.append(dict(values)))
    monkeypatch.setattr(backup_cli, "_services", lambda: set())
    monkeypatch.setattr(backup_cli, "_compose", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(backup_cli, "_wait_clickhouse", lambda: None)
    queries = []
    monkeypatch.setattr(backup_cli, "_sql", lambda query, **_kw: queries.append(query))

    def snapshot(root):
        db_path = root / "auth" / "gaze.sqlite3"
        db_path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("CREATE TABLE auth_sessions (revoked_at TEXT)")
            db.execute("INSERT INTO auth_sessions VALUES (NULL)")
            db.commit()
        ch_path = root / "clickhouse" / "activity.zip"
        ch_path.parent.mkdir()
        with zipfile.ZipFile(ch_path, "w") as archive:
            archive.writestr("metadata.json", "{}")

    metadata = {
        "gaze_version": "0.4.0", "sqlite_schema_version": 3,
        "clickhouse_schema_version": 1,
        "config": {"API_PORT": "9999", "CLICKHOUSE_PASSWORD": "old-password", "COOKIE_SECURE": "false",
                   "COOKIE_PATH": "/",
                   "GAZE_API_IMAGE": "old-api", "CLICKHOUSE_IMAGE": "old-clickhouse",
                   "GAZE_VERSION": "0.4.0", "GAZE_SCHEMA_VERSION": "0"},
    }
    source = create_backup(tmp_path / "source.gazebak", "correct horse battery",
                           snapshot=snapshot, metadata=metadata)
    backup_cli.restore_data_from_backup(source, "correct horse battery", safety_backup=False)
    with closing(sqlite3.connect(data / "auth" / "gaze.sqlite3")) as db:
        assert db.execute("SELECT revoked_at FROM auth_sessions").fetchone()[0]
    assert saved_config[0]["API_PORT"] == "18080"
    assert saved_config[0]["CLICKHOUSE_PASSWORD"] == "current-internal-password"
    assert saved_config[0]["COOKIE_SECURE"] == "true"
    assert saved_config[0]["COOKIE_PATH"] == "/api"
    for key in ("GAZE_API_IMAGE", "CLICKHOUSE_IMAGE", "GAZE_VERSION", "GAZE_SCHEMA_VERSION"):
        assert saved_config[0][key] == current[key]
    assert queries[0] == "DROP DATABASE IF EXISTS gaze"
    assert queries[1].startswith("RESTORE DATABASE gaze FROM Disk(")
    backup_cli.restore_data_from_backup(source, "correct horse battery", safety_backup=False,
                                        invalidate_sessions=False)
    with closing(sqlite3.connect(data / "auth" / "gaze.sqlite3")) as db:
        assert db.execute("SELECT revoked_at FROM auth_sessions").fetchone()[0] is None


@pytest.mark.parametrize("fail_health", [0, 1, 2])
def test_restore_holds_maintenance_through_snapshot_health_and_rollback(monkeypatch, tmp_path, fail_health):
    data = _environment(monkeypatch, tmp_path)
    marker = data / "auth" / ".maintenance"
    marker.parent.mkdir()
    calls = []

    def compose(*args, **kwargs):
        assert marker.exists()
        calls.append(("compose", args))
        return subprocess.CompletedProcess(args, 0, "", "")

    def snapshot(*args, **kwargs):
        assert marker.exists()
        calls.append(("snapshot",))
        return data / "safety.gazebak"

    def restore_data(path, password=None, **kwargs):
        assert marker.exists()
        calls.append(("restore", path, kwargs))

    def health(*args, **kwargs):
        assert marker.exists()
        calls.append(("health",))
        failed = sum(call[0] == "health" for call in calls) <= fail_health
        return (not failed, "test failure" if failed else "")

    metadata = {"sqlite_schema_version": 1, "clickhouse_schema_version": 1}
    monkeypatch.setattr(backup_cli, "inspect_backup", lambda *a: nullcontext(SimpleNamespace(root=tmp_path, metadata=metadata)))
    monkeypatch.setattr(backup_cli, "is_encrypted_backup", lambda *_: False)
    monkeypatch.setattr(backup_cli, "prepare_archive", lambda *_: None)
    monkeypatch.setattr(backup_cli.getpass, "getpass", lambda *_: "correct horse battery")
    monkeypatch.setattr("builtins.input", lambda *_: "RESTORE")
    monkeypatch.setattr(backup_cli, "_services", lambda: {"api", "clickhouse"})
    monkeypatch.setattr(backup_cli.gaze, "compose", compose)
    monkeypatch.setattr(backup_cli, "_compose", compose)
    monkeypatch.setattr(backup_cli, "create_managed_backup", snapshot)
    monkeypatch.setattr(backup_cli, "restore_data_from_backup", restore_data)
    monkeypatch.setattr(backup_cli, "_restore_data", lambda root, metadata, **kwargs: restore_data(root, **kwargs))
    monkeypatch.setattr(backup_cli.gaze, "health", health)
    if fail_health:
        with pytest.raises(backup_cli.BackupError, match="health checks"):
            backup_cli.restore([str(tmp_path / "source.gazebak")])
        restores = [call for call in calls if call[0] == "restore"]
        assert restores[1][1] == data / "safety.gazebak"
        assert restores[1][2]["invalidate_sessions"] is False
        assert sum(call[0] == "health" for call in calls) == 2
    else:
        backup_cli.restore([str(tmp_path / "source.gazebak")])
        assert sum(call[0] == "health" for call in calls) == 1
    assert calls[0] == ("compose", ("stop", "-t", "30", "api"))
    assert marker.exists() == (fail_health == 2)
