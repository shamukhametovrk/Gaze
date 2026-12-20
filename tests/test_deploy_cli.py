from __future__ import annotations

import pytest
import os
import subprocess
import sys
from pathlib import Path


def load_cli(monkeypatch, tmp_path):
    import deploy.gaze as cli

    monkeypatch.setattr(cli, "ROOT", tmp_path / "app" / "gaze")
    monkeypatch.setattr(cli, "CONFIG", tmp_path / "config" / "gaze")
    monkeypatch.setattr(cli, "DATA", tmp_path / "data" / "gaze")
    monkeypatch.setattr(cli, "ENV", cli.CONFIG / "gaze.env")
    return cli


def test_config_write_is_private_and_atomic(monkeypatch, tmp_path):
    cli = load_cli(monkeypatch, tmp_path)
    cli.save_config({"API_PORT": "8123", "GAZE_DATA_DIR": str(cli.DATA)})
    assert cli.config()["API_PORT"] == "8123"
    if os.name != "nt":
        assert (cli.CONFIG / "gaze.env").stat().st_mode & 0o777 == 0o600
    assert not (cli.CONFIG / "gaze.tmp").exists()


def test_missing_configuration_fails_closed(monkeypatch, tmp_path):
    cli = load_cli(monkeypatch, tmp_path)
    with pytest.raises(SystemExit):
        cli.config()


def test_deletion_paths_reject_overlap(monkeypatch, tmp_path):
    cli = load_cli(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "DATA", cli.ROOT / "data")
    with pytest.raises(SystemExit):
        cli.safe_deletion_paths()


def test_deletion_paths_accept_separate_managed_directories(monkeypatch, tmp_path):
    cli = load_cli(monkeypatch, tmp_path)
    cli.safe_deletion_paths()


def test_status_reports_partially_running_components_as_error(monkeypatch, tmp_path, capsys):
    cli = load_cli(monkeypatch, tmp_path)
    cli.save_config({"API_PORT": "18080"})
    monkeypatch.setattr(cli, "compose", lambda *a, **k: subprocess.CompletedProcess(a, 0, "api\n", ""))
    monkeypatch.setattr(cli, "health", lambda *_: (True, ""))
    with pytest.raises(SystemExit):
        cli.status()
    assert "not healthy" in capsys.readouterr().err


def test_reset_password_handles_crlf_from_docker_compose(monkeypatch, tmp_path):
    from app.auth_models import AuthStore, verify_password

    cli = load_cli(monkeypatch, tmp_path)
    database = tmp_path / "gaze.sqlite3"
    store = AuthStore(str(database))
    store.initialize("original-password-123")
    password = "replacement-password-123"
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: password)
    monkeypatch.setattr(cli, "running", lambda: True)

    def compose(*args, **kwargs):
        assert args[:3] == ("exec", "-T", "api")
        script = args[-1].replace("/service/backend", (Path(__file__).resolve().parents[1] / "backend").as_posix())
        script = script.replace("sqlite:////data/gaze.sqlite3", database.as_posix())
        return subprocess.run(
            [sys.executable, "-c", script],
            input=kwargs["input_data"].replace("\n", "\r\n"),
            text=True,
            capture_output=True,
        )

    monkeypatch.setattr(cli, "compose", compose)
    cli.reset_password()
    assert verify_password(password, store.password_hash())
    assert not verify_password(password + "\r", store.password_hash())


def test_port_change_rolls_back_after_compose_failure(monkeypatch, tmp_path, capsys):
    cli = load_cli(monkeypatch, tmp_path)
    cli.save_config({"API_PORT": "18080"})
    monkeypatch.setattr(cli, "running", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "18081")
    class Socket:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def bind(self, address): pass
    monkeypatch.setattr(cli.socket, "socket", Socket)
    calls = []
    def compose(*args, **kwargs):
        calls.append(cli.config()["API_PORT"])
        return subprocess.CompletedProcess(args, int(len(calls) == 1), "", "failed")
    monkeypatch.setattr(cli, "compose", compose)
    monkeypatch.setattr(cli, "health", lambda p: (p == 18080, ""))
    with pytest.raises(SystemExit):
        cli.port_change()
    assert calls == ["18081", "18080"]
    assert cli.config()["API_PORT"] == "18080"
    assert "rollback succeeded" in capsys.readouterr().err


def test_failed_start_stops_only_new_components(monkeypatch, tmp_path, capsys):
    cli = load_cli(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "running_components", lambda: {"clickhouse"})
    calls = []
    def compose(*args, **kwargs):
        calls.append(args)
        if args[0] == "up":
            return subprocess.CompletedProcess(args, 1, "", "port occupied")
        if args[0] == "ps":
            return subprocess.CompletedProcess(args, 0, "api\nclickhouse\n" if len(calls) == 2 else "clickhouse\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(cli, "compose", compose)
    with pytest.raises(SystemExit):
        cli.start()
    assert ("stop", "api") in calls
    assert "clickhouse" in capsys.readouterr().err


def test_help_command_does_not_change_state(monkeypatch, tmp_path, capsys):
    cli = load_cli(monkeypatch, tmp_path)
    cli.main(["help", "port"])
    assert "Example: gaze port" in capsys.readouterr().out
    assert not cli.CONFIG.exists()
    with pytest.raises(SystemExit):
        cli.main(["help", "unknown"])
    assert "gaze help" in capsys.readouterr().err
