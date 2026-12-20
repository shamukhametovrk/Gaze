"""Regression checks for maintenance failures and backup pause boundaries."""

import subprocess

import pytest

from deploy import backup, backup_cli, gaze


@pytest.mark.parametrize("failure", ["compose", "health"])
def test_port_change_rolls_back_after_failure(monkeypatch, tmp_path, failure):
    values = {"API_PORT": "8123"}
    saved, calls = [], []
    monkeypatch.setattr(gaze, "port", lambda: int(values["API_PORT"]))
    monkeypatch.setattr(gaze, "running", lambda: True)
    monkeypatch.setattr(gaze, "config", lambda: dict(values))

    def save(config):
        values.update(config)
        saved.append(values["API_PORT"])

    def compose(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1 and failure == "compose":
            # compose(check=True) reports failure through fail().
            gaze.fail("compose failed")
        return subprocess.CompletedProcess(args, 0, "", "")

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def bind(self, address):
            pass

    monkeypatch.setattr(gaze, "save_config", save)
    monkeypatch.setattr(gaze, "compose", compose)
    monkeypatch.setattr(gaze, "health", lambda port: (port == 8123, "unhealthy"))
    monkeypatch.setattr(gaze.socket, "socket", Socket)
    monkeypatch.setattr("builtins.input", lambda _: "9123")
    with pytest.raises(SystemExit):
        gaze.port_change()
    assert saved == ["9123", "8123"]
    assert len(calls) == 2
    assert values["API_PORT"] == "8123"


@pytest.mark.parametrize("snapshot_fails", [False, True])
def test_backup_resumes_before_packing_even_on_snapshot_failure(monkeypatch, tmp_path, snapshot_fails):
    events = []
    metadata = {"gaze_version": "1", "sqlite_schema_version": 1, "clickhouse_schema_version": 1}

    def snapshot(root):
        events.append("snapshot")
        if snapshot_fails:
            raise RuntimeError("snapshot failed")
        (root / "data").write_text("data")

    def pause():
        events.append("pause")
        return True

    def resume():
        events.append("resume")

    def pack(*args):
        events.append("pack")
        raise RuntimeError("packing failed")

    monkeypatch.setattr(backup, "_make_archive", pack)
    with pytest.raises(RuntimeError):
        backup.create_backup(tmp_path / "out.gazebak",
                             snapshot=snapshot, metadata=metadata, pause=pause, resume=resume)
    assert events == ["pause", "snapshot", "resume"] + ([] if snapshot_fails else ["pack"])
    assert not (tmp_path / "out.gazebak").exists()


def test_backup_resume_failure_never_publishes(monkeypatch, tmp_path):
    def resume():
        raise RuntimeError("API did not recover")

    monkeypatch.setattr(backup, "_make_archive", lambda *args: pytest.fail("packed before recovery"))
    with pytest.raises(RuntimeError, match="API did not recover"):
        backup.create_backup(tmp_path / "out.gazebak",
                             snapshot=lambda root: (root / "data").write_text("data"),
                             metadata={}, pause=lambda: True, resume=resume)
    assert not (tmp_path / "out.gazebak").exists()


def test_snapshot_deadline_reserves_time_for_api_recovery(monkeypatch, tmp_path):
    clock = [0.0]
    services = {"api", "clickhouse"}
    calls = []
    monkeypatch.setattr(backup_cli.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(backup_cli.gaze, "COMPOSE", tmp_path / "compose")
    monkeypatch.setattr(backup_cli.gaze, "ENV", tmp_path / "env")
    monkeypatch.setattr(backup_cli.gaze, "DATA", tmp_path / "data")
    backup_cli.gaze.COMPOSE.touch()
    backup_cli.gaze.ENV.touch()
    monkeypatch.setattr(backup_cli, "_metadata", lambda: {})
    monkeypatch.setattr(backup_cli.gaze, "port", lambda: 8123)
    monkeypatch.setattr(backup_cli.gaze, "health", lambda *a, **k: (True, ""))
    monkeypatch.setattr(backup_cli, "_wait_clickhouse", lambda: None)

    def compose(*args, **kwargs):
        calls.append(args)
        if args[0] == "ps":
            return subprocess.CompletedProcess(args, 0, " ".join(services), "")
        if args[0] == "stop":
            services.discard("api")
        if args[0] == "up":
            services.add("api")
        return subprocess.CompletedProcess(args, 0, "", "")

    def slow_snapshot(path):
        clock[0] = backup_cli.MAX_PAUSE_SECONDS - backup_cli.RESUME_RESERVE_SECONDS
        backup_cli._remaining(1)

    monkeypatch.setattr(backup_cli, "_compose", compose)
    monkeypatch.setattr(backup_cli, "_sqlite_snapshot", slow_snapshot)
    with pytest.raises(backup.BackupError, match="time budget"):
        backup_cli.create_managed_backup(tmp_path / "out.gazebak")
    assert ("up", "-d", "api") in calls
    assert services == {"api", "clickhouse"}
    assert not (tmp_path / "out.gazebak").exists()
    assert backup_cli._deadline.get() is None
