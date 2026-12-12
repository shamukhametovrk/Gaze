"""Regression coverage for the installed Windows versioned layout."""

from pathlib import Path

from windows_agent import updater


def test_launch_update_finds_install_root_from_versioned_executable(tmp_path, monkeypatch):
    install = tmp_path / "Programs" / "Gaze"
    app = install / "versions" / "0.5.0" / "Gaze.exe"
    helper = install / "GazeUpdate.exe"
    app.parent.mkdir(parents=True)
    (install / "current.json").write_text('{"version":"0.5.0"}', encoding="utf-8")
    helper.write_bytes(b"helper")
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater.sys, "executable", str(app))
    launched = []
    monkeypatch.setattr(updater.subprocess, "Popen", lambda args, **kwargs: launched.append((args, kwargs)))

    updater.launch_update(tmp_path / "update.zip", "a" * 64)

    assert launched[0][0][0] == str(helper)
    assert launched[0][1]["cwd"] == str(install)
