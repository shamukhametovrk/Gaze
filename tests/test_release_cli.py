import sys
import types
import io
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from deploy import release_cli


def make_bundle(entries):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name, content in entries.items():
            data = content.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return output.getvalue()


class Selection:
    version = "1.2.0"
    images = {"api": "ghcr.io/shamukhametovrk/gaze-api@sha256:" + "a" * 64,
              "clickhouse": "clickhouse/clickhouse-server@sha256:" + "b" * 64}
    bundle_sha256 = "c" * 64


def setup_cli(monkeypatch, tmp_path, *, running=True, health=(True, ""), deploy_code=0):
    values = {"GAZE_VERSION": "1.1.0", "GAZE_SCHEMA_VERSION": "1", "API_PORT": "8123",
              "GAZE_API_IMAGE": "ghcr.io/shamukhametovrk/gaze-api@sha256:" + "c" * 64,
              "CLICKHOUSE_IMAGE": "clickhouse/clickhouse-server@sha256:" + "d" * 64}
    events = []
    monkeypatch.setattr(release_cli.lifecycle, "config", lambda: dict(values))
    monkeypatch.setattr(release_cli.lifecycle, "running", lambda: running)
    monkeypatch.setattr(release_cli.lifecycle, "port", lambda: 8123)
    monkeypatch.setattr(release_cli.lifecycle, "health", lambda port: health)
    monkeypatch.setattr(release_cli.lifecycle, "save_config", lambda v: (values.clear(), values.update(v), events.append(("save", dict(v)))))
    def compose(*args, check=True, **kwargs):
        events.append(("compose", args))
        code = deploy_code if args and args[0] == "up" else 0
        return SimpleNamespace(returncode=code, stdout="", stderr="failed" if code else "")
    monkeypatch.setattr(release_cli.lifecycle, "compose", compose)
    (tmp_path / "auth").mkdir()
    monkeypatch.setattr(release_cli.lifecycle, "DATA", tmp_path)
    monkeypatch.setattr(release_cli.release, "resolve_update", lambda *a, **k: Selection())
    monkeypatch.setattr(release_cli.release, "download_management_bundle", lambda selection: b"verified bundle")
    monkeypatch.setattr(release_cli, "stage_management_bundle", lambda payload, root: tmp_path / "staged")
    monkeypatch.setattr(release_cli, "activate_management_bundle", lambda work, root: events.append(("activate", work)))
    monkeypatch.setattr(release_cli, "restore_management_bundle", lambda work, root: events.append(("restore_bundle", work)))
    monkeypatch.setattr(release_cli, "_image_pull", lambda image: events.append(("pull", image)))
    return values, events


def backup_module(monkeypatch, events, *, restore_error=None):
    module = types.ModuleType("deploy.backup_cli")
    def create(path, **kwargs):
        events.append(("backup", Path(path), kwargs))
        return Path(path)
    def restore(path, password=None, *, safety_backup=True, invalidate_sessions=True):
        events.append(("restore", Path(path), password, safety_backup, invalidate_sessions))
        if restore_error:
            raise RuntimeError(restore_error)
    module.create_managed_backup = create
    module.restore_data_from_backup = restore
    monkeypatch.setitem(sys.modules, "deploy.backup_cli", module)


def test_update_stages_images_then_backs_up_deploys_and_preserves_stopped_state(monkeypatch, tmp_path):
    values, events = setup_cli(monkeypatch, tmp_path, running=False)
    backup_module(monkeypatch, events)
    release_cli.update([])
    assert [e[0] for e in events[:3]] == ["pull", "pull", "backup"]
    assert values["GAZE_VERSION"] == "1.2.0"
    assert any(e[0] == "compose" and e[1][0] == "stop" for e in events)
    assert any(e[0] == "activate" for e in events)


def test_failed_health_restores_data_and_previous_images(monkeypatch, tmp_path):
    values, events = setup_cli(monkeypatch, tmp_path, running=True, health=(False, "api unhealthy"))
    backup_module(monkeypatch, events)
    with pytest.raises(SystemExit):
        release_cli.update([])
    assert values["GAZE_VERSION"] == "1.1.0"
    # Both the candidate and the restored API failed their health checks.
    assert (tmp_path / "auth" / ".maintenance").exists()
    assert values["GAZE_API_IMAGE"].endswith("c" * 64)
    assert any(e[0] == "restore" and e[3] is False for e in events)
    assert any(e[0] == "restore" and e[4] is False for e in events)
    assert any(e[0] == "restore_bundle" for e in events)


def test_management_bundle_is_staged_and_can_be_rolled_back(tmp_path):
    root = tmp_path / "install"
    (root / "deploy").mkdir(parents=True)
    (root / "deploy/gaze.py").write_text("old cli")
    (root / "docker-compose.yml").write_text("old compose")
    names = ["deploy/gaze", "deploy/gaze.py", "deploy/images.py", "deploy/release.py", "deploy/release_cli.py",
                 "deploy/backup.py", "deploy/backup_history.py", "deploy/backup_migrations.py",
                 "deploy/backup_state.py", "deploy/backup_schedule.py",
                 "deploy/backup_cli.py", "deploy/backup_disk.xml", "deploy/VERSION",
                 "docker-compose.yml"]
    work = release_cli.stage_management_bundle(make_bundle({name: "new" for name in names}), root)
    release_cli.activate_management_bundle(work, root)
    assert (root / "deploy/gaze.py").read_text() == "new"
    assert (root / "docker-compose.yml").read_text() == "new"
    release_cli.restore_management_bundle(work, root)
    assert (root / "deploy/gaze.py").read_text() == "old cli"
    assert (root / "docker-compose.yml").read_text() == "old compose"


def test_management_bundle_rejects_traversal(tmp_path):
    root = tmp_path / "install"
    root.mkdir()
    with pytest.raises(ValueError, match="Unsafe"):
        release_cli.stage_management_bundle(make_bundle({"../escape": "bad"}), root)


@pytest.mark.parametrize("running", [True, False])
def test_early_failure_restores_bundle_without_replacing_data(monkeypatch, tmp_path, capsys, running):
    values, events = setup_cli(monkeypatch, tmp_path, running=running)
    backup_module(monkeypatch, events)
    marker = tmp_path / "auth" / ".maintenance"

    def fail_activation(*args):
        assert marker.exists()
        raise OSError("activation failed")

    monkeypatch.setattr(release_cli, "activate_management_bundle", fail_activation)
    with pytest.raises(SystemExit):
        release_cli.update([])
    assert "previous version restored; data was unchanged" in capsys.readouterr().err
    assert values["GAZE_VERSION"] == "1.1.0"
    assert not marker.exists()
    assert not any(e[0] == "restore" for e in events)
    assert any(e[0] == "restore_bundle" for e in events)
    assert any(e[0] == "compose" and e[1][0] == "up" for e in events) == running


@pytest.mark.parametrize("backup_error", [True, False])
def test_update_drains_before_snapshot_and_gates_until_health(monkeypatch, tmp_path, backup_error):
    values, events = setup_cli(monkeypatch, tmp_path)
    backup_module(monkeypatch, events)
    marker = tmp_path / "auth" / ".maintenance"
    checks = []

    def snapshot(*args, **kwargs):
        checks.append(("snapshot", marker.exists()))
        if backup_error:
            raise OSError("snapshot failed")

    def health(port):
        checks.append(("health", marker.exists()))
        return True, ""

    monkeypatch.setattr(sys.modules["deploy.backup_cli"], "create_managed_backup", snapshot)
    monkeypatch.setattr(release_cli.lifecycle, "health", health)
    if backup_error:
        with pytest.raises(SystemExit):
            release_cli.update([])
        assert values["GAZE_VERSION"] == "1.1.0"
        assert checks == [("snapshot", True), ("health", True)]
    else:
        release_cli.update([])
        assert checks == [("snapshot", True), ("health", True)]
    calls = [e[1] for e in events if e[0] == "compose"]
    assert calls[0] == ("stop", "-t", "30", "api")
    assert calls[1][0] == "up"
    assert not marker.exists()


def test_snapshot_failure_keeps_gate_if_api_cannot_recover(monkeypatch, tmp_path):
    values, events = setup_cli(monkeypatch, tmp_path, health=(False, "unavailable"))
    backup_module(monkeypatch, events)

    def fail_snapshot(*args):
        raise OSError("snapshot failed")

    monkeypatch.setattr(sys.modules["deploy.backup_cli"], "create_managed_backup", fail_snapshot)
    with pytest.raises(SystemExit):
        release_cli.update([])
    assert values["GAZE_VERSION"] == "1.1.0"
    assert (tmp_path / "auth" / ".maintenance").exists()
