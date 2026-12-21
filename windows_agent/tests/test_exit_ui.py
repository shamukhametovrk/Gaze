from types import SimpleNamespace

from windows_agent.app import GazeWindow
from windows_agent.desktop_win import NativeTray


class Variable:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


def test_logout_removes_persisted_token_and_blocks_duplicate_commands():
    events = []
    app = GazeWindow.__new__(GazeWindow)
    app._logging_out = False
    app.api = SimpleNamespace(token="token")
    app.collector = SimpleNamespace(begin_logout=lambda deadline: events.append(("begin", deadline)),
                                    logout=lambda: events.append("logout"))
    app.vault = SimpleNamespace(save=lambda token: events.append(("vault", token)))
    app.root = SimpleNamespace(after=lambda delay, callback: events.append("finish scheduled"))
    workers = []
    app._start_worker = workers.append
    app.logout()
    app.logout()
    assert events[0][0] == "begin"
    deadline = events[0][1]
    assert events == [("begin", deadline), ("vault", None)]
    assert len(workers) == 1
    workers[0]()
    assert events == [("begin", deadline), ("vault", None), "logout", "finish scheduled"]


def test_tray_and_window_show_queue_and_warn_only_on_new_losses():
    warnings, states = [], []
    app = GazeWindow.__new__(GazeWindow)
    app.language = Variable("en")
    app.consent_var = Variable(True)
    app.api = SimpleNamespace(token="token", connected=True)
    app.collector = SimpleNamespace(paused=False, status="Сбор активен")
    app.store = SimpleNamespace(pending_count=12, dropped_count=3)
    app._last_dropped_count = 1
    app.eye_state = "active"
    app.tray = SimpleNamespace(set_status=lambda *args: states.append(args), warn_loss=warnings.append)
    app._sync_tray()
    app._sync_tray()
    assert app.queue_status() == "Queue: 12 pending, 3 lost"
    assert "12 pending, 3 lost" in states[-1][0]
    assert warnings == [2]


def test_native_tray_loss_notification_uses_warning_icon():
    tray = NativeTray.__new__(NativeTray)
    tray._added = True
    tray.language = "ru"
    tray.data = NativeTray._NotifyIconDataW()
    tray.data.uFlags = NativeTray.NIF_TIP
    sent = []
    tray.shell32 = SimpleNamespace(Shell_NotifyIconW=lambda action, data: sent.append(action))
    tray.warn_loss(4)
    assert sent == [NativeTray.NIM_MODIFY]
    assert "4" in tray.data.szInfo
    assert tray.data.dwInfoFlags == 2
    assert tray.data.uFlags == NativeTray.NIF_TIP


def test_window_shows_collection_and_connection_independently():
    app = GazeWindow.__new__(GazeWindow)
    app.language = Variable("en")
    app.consent_var = Variable(True)
    app.api = SimpleNamespace(token="token", connected=False)
    app.collector = SimpleNamespace(paused=True, running=False)
    status = app.window_status()
    assert "Paused" in status
    assert "Signed in" in status
    assert "Permission granted" in status
    assert "Offline" in status


def test_restart_ignores_stale_vault_after_logout_or_server_change():
    app = GazeWindow.__new__(GazeWindow)
    app.api = SimpleNamespace(base_url="https://gaze.example")
    app.vault = SimpleNamespace(load=lambda: "old-token")
    app.store = SimpleNamespace(server_url=app.api.base_url)
    app._restore_session()
    assert app.api.token == "old-token"
    for binding in (None, "https://other.example"):
        app.store.server_url = binding
        app._restore_session()
        assert app.api.token is None


def test_signed_out_tray_does_not_read_locked_queue():
    window = GazeWindow.__new__(GazeWindow)
    window.language = Variable("en")
    window.consent_var = Variable(True)
    window.api = SimpleNamespace(token=None)
    window.eye_state = "idle"
    states = []
    window.tray = SimpleNamespace(set_status=lambda *args: states.append(args))
    window._sync_tray()
    assert states == [(window.tray_status(), "idle")]
