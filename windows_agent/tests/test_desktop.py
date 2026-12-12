from __future__ import annotations

from windows_agent.app import GazeWindow
from windows_agent.api import ApiError
from windows_agent.desktop_win import NativeTray, SingleInstance, StartupRegistration


class Variable:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Root:
    def __init__(self):
        self.calls = []

    def withdraw(self):
        self.calls.append("withdraw")

    def deiconify(self):
        self.calls.append("deiconify")

    def state(self, value):
        self.calls.append(("state", value))

    def lift(self):
        self.calls.append("lift")

    def focus_force(self):
        self.calls.append("focus")


def test_non_windows_desktop_integrations_are_safe_noops(monkeypatch):
    monkeypatch.setattr("windows_agent.desktop_win.sys.platform", "linux")
    assert StartupRegistration().available() is False
    assert StartupRegistration().enabled() is False
    StartupRegistration().set_enabled(True)
    instance = SingleInstance()
    assert instance.acquire()
    instance.close()


def test_close_hides_window_and_explains_tray_once(tmp_path, monkeypatch):
    app = GazeWindow.__new__(GazeWindow)
    app.root = Root()
    app.config = {}
    app.config_path = tmp_path / "settings.json"
    app.url_var = Variable("https://example.test/api/v1")
    app.consent_var = Variable(False)
    app.language = Variable("en")
    prompts = []
    monkeypatch.setattr("windows_agent.app.messagebox.showinfo", lambda *args, **kwargs: prompts.append(args))

    app.close()
    app.close()

    assert len(prompts) == 1
    assert app.root.calls == ["withdraw", "withdraw"]
    assert app.config["hide_tip_shown"] is True
    assert app.config_path.exists()


def test_show_restores_and_focuses_the_existing_window():
    app = GazeWindow.__new__(GazeWindow)
    app.root = Root()

    app.show()

    assert app.root.calls == ["deiconify", ("state", "normal"), "lift", "focus"]


def test_tray_status_covers_login_consent_pause_and_pending_queue():
    class Store:
        def all(self):
            return [{"state": "pending"}, {"state": "rejected"}, {"state": "pending"}]

    class Collector:
        status = "Сбор активен"
        paused = False

    app = GazeWindow.__new__(GazeWindow)
    app.api = type("Api", (), {"token": "session"})()
    app.store = Store()
    app.collector = Collector()
    app.language = Variable("en")
    app.consent_var = Variable(True)
    status = app.tray_status()
    assert "Signed in" in status and "Collection active" in status and "queue 2" in status

    app.collector.paused = True
    assert "Collection paused" in app.tray_status()
    app.consent_var.set(False)
    assert "Allow Gaze" in app.tray_status()


def test_native_tray_menu_includes_status_and_dispatches_pause():
    class User32:
        def __init__(self):
            self.items = []

        def CreatePopupMenu(self):
            return 5

        def AppendMenuW(self, menu, flags, item, label):
            self.items.append((flags, item, label))
            return True

        def GetCursorPos(self, point):
            point._obj.x, point._obj.y = 5, 6
            return True

        def SetForegroundWindow(self, hwnd):
            return True

        def TrackPopupMenu(self, menu, flags, x, y, reserved, hwnd, rect):
            return NativeTray.ID_PAUSE

        def DestroyMenu(self, menu):
            return True

    actions = []
    tray = NativeTray.__new__(NativeTray)
    tray.language = "en"
    tray.hwnd = 1
    tray.user32 = User32()
    tray.callbacks = {"status": lambda: "Signed in; Collection active; queue 2",
                      "paused": lambda: False, "open": lambda: actions.append("open"),
                      "toggle_pause": lambda: actions.append("pause"),
                      "logout": lambda: actions.append("logout"), "quit": lambda: actions.append("quit")}

    tray._show_menu()

    status_item = tray.user32.items[0]
    assert status_item[0] == 0x2 and "queue 2" in status_item[2]
    assert tray.user32.items[1] == (0x800, 0, "-")
    assert actions == ["pause"]


def test_login_explains_authentication_and_server_compatibility_errors():
    app = GazeWindow.__new__(GazeWindow)
    app.language = Variable("en")

    assert app.login_error(ApiError(401, {"code": "invalid_password"})) == "Incorrect password"
    assert app.login_error(ApiError(0, {"code": "api_version_unsupported"})) == "Incompatible Gaze server API"
    assert app.login_error(ApiError(0, {"code": "api_version_missing"})) == "Gaze server did not report its API version"
    assert app.login_error(ApiError(404, {"code": "not_found"})) == "This address does not point to a Gaze API"
    app.language.value = "ru"
    assert app.login_error(ApiError(0, {"code": "api_version_unsupported"})) == "Версия API сервера Gaze несовместима"

