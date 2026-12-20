from types import SimpleNamespace
from unittest.mock import Mock

from windows_agent.app import GazeWindow
from windows_agent.desktop_win import NativeTray
from windows_agent.updater import UpdateCheck


def test_update_schedule_checks_in_background_and_reschedules_daily():
    app = GazeWindow.__new__(GazeWindow)
    app._closing = False
    app.root = SimpleNamespace(after=Mock())
    app.check_updates = Mock()
    app._schedule_updates()
    app.check_updates.assert_called_once_with(background=True)
    delay, callback = app.root.after.call_args.args
    assert delay == 86_400_000
    assert callback == app._schedule_updates


def test_tray_update_item_only_when_available():
    tray = NativeTray.__new__(NativeTray)
    tray.language = "en"
    tray._state = "active"
    tray.callbacks = {"paused": lambda: False, "signed_in": lambda: True,
                      "update_available": lambda: False}
    _, items = tray._menu_text()
    assert not any(action == "update" for _, action, _ in items)
    tray.callbacks["update_available"] = lambda: True
    _, items = tray._menu_text()
    assert any(action == "update" for _, action, _ in items)


def test_background_update_ready_does_not_open_dialog_and_ignores_old_server(monkeypatch):
    dialogs = []
    for name in ("showinfo", "showerror", "askyesno"):
        monkeypatch.setattr("windows_agent.app.messagebox." + name, lambda *args, **kwargs: dialogs.append(args))
    app = GazeWindow.__new__(GazeWindow)
    app._closing = False
    app.update_button = Mock()
    app.api = SimpleNamespace(base_url="https://current.example")
    app._available_update = None
    app.update_badge = Mock()
    app.show_update = Mock()
    check = UpdateCheck(available=True, version="9.0.0")
    app._update_ready(check, "https://old.example", True)
    assert app._available_update is None
    app.update_badge.pack.assert_not_called()
    app._update_ready(check, "https://current.example", True)
    assert app._available_update == check
    app.update_badge.pack.assert_called_once()
    app.show_update.assert_not_called()
    assert not dialogs


def test_background_errors_are_silent_and_success_clears_badge(monkeypatch):
    dialogs = []
    for name in ("showinfo", "showerror", "askyesno"):
        monkeypatch.setattr("windows_agent.app.messagebox." + name, lambda *args, **kwargs: dialogs.append(args))
    app = GazeWindow.__new__(GazeWindow)
    app._closing = False
    app.api = SimpleNamespace(base_url="https://current.example")
    app.update_button = Mock()
    app.update_badge = Mock()
    app.show_update = Mock()
    app._available_update = UpdateCheck(available=True, version="9.0.0")
    app._update_ready(UpdateCheck(available=False, error="offline"), app.api.base_url, True)
    app._update_ready(UpdateCheck(available=False), app.api.base_url, True)
    assert app._available_update is None
    app.update_badge.pack_forget.assert_called_once()
    app.show_update.assert_not_called()
    assert not dialogs


def test_manual_check_opens_available_update():
    app = GazeWindow.__new__(GazeWindow)
    app._closing = False
    app.api = SimpleNamespace(base_url="https://current.example")
    app.update_button = Mock()
    app.update_badge = Mock()
    app.show_update = Mock()
    check = UpdateCheck(available=True, version="9.0.0")
    app._update_ready(check, app.api.base_url, False)
    app.show_update.assert_called_once_with()
