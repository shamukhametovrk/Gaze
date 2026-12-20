import uuid
import time

from windows_agent.agent import Collector
from windows_agent.app import GazeWindow, default_language
from windows_agent.api import ApiError, GazeApi
from windows_agent.store import QueueStore
from windows_agent.platform_win import Foreground


class FakeProbe:
    def __init__(self):
        self.active = Foreground("notepad.exe", "Notepad")
        self.is_locked = False

    def foreground(self):
        return None if self.is_locked else self.active

    def locked(self):
        return self.is_locked


class FakeClock:
    def __init__(self):
        self.wall = 1_800_000_000.0
        self.mono = 100.0

    def now(self):
        return self.wall

    def monotonic(self):
        return self.mono

    def advance(self, seconds):
        self.wall += seconds
        self.mono += seconds


class FakeApi:
    def __init__(self):
        self.token = None
        self.base_url = "https://gaze.example"
        self.connected = True
        self.sent = []

    def login(self, password, collector_id):
        self.token = "token"

    def send(self, events, timeout=None):
        self.sent.extend(events)

    def logout(self, timeout=3):
        self.token = None
        return True


def setup(tmp_path):
    store = QueueStore(tmp_path / "queue.sqlite3")
    clock, probe, api = FakeClock(), FakeProbe(), FakeApi()
    store.set_server_url(api.base_url)
    collector = Collector(store, api, probe, clock)
    collector.set_allowed(True)
    return collector, store, clock, probe, api


def wait_for_sender(collector):
    deadline = time.monotonic() + 2
    while collector.sender_active and time.monotonic() < deadline:
        time.sleep(0.005)
    assert not collector.sender_active


def test_consent_login_and_minute_flush_keeps_adjacent_ids(tmp_path):
    collector, store, clock, _, _ = setup(tmp_path)
    collector.tick()
    assert collector.current_id is None  # no collection without login
    collector.api.token = "token"
    collector.tick()
    first = collector.current_id
    clock.advance(60)
    collector.tick()
    wait_for_sender(collector)
    event = collector.api.sent[0]
    assert event["interval_id"] == first
    assert event["end_reason"] == "periodic_flush"
    assert event["ended_at"].endswith("00.000Z")
    assert collector.current_id != first
    assert uuid.UUID(first).version == 4


def test_target_change_and_lock_close_intervals(tmp_path):
    collector, store, clock, probe, _ = setup(tmp_path)
    collector.api.token = "token"
    collector.set_allowed(True)
    collector.tick()
    clock.advance(3)
    probe.active = Foreground("calc.exe", "Calculator")
    collector.tick()
    assert store.all()[0]["event"]["end_reason"] == "target_changed"
    clock.advance(3)
    probe.is_locked = True
    collector.tick()
    wait_for_sender(collector)
    collector.flush()
    assert [event["end_reason"] for event in collector.api.sent] == ["target_changed", "device_locked"]


def test_sleep_does_not_count_gap_and_permission_revocation_stops(tmp_path):
    collector, store, clock, _, _ = setup(tmp_path)
    collector.api.token = "token"
    collector.tick()
    clock.advance(2)
    collector.tick()
    clock.wall += 90  # suspend/resume gap that did not advance monotonic clock
    collector.tick()
    item = store.all()[0]["event"]
    assert item["end_reason"] == "system_sleep"
    assert item["ended_at"].endswith("02.000Z")
    collector.tick()
    collector.set_allowed(False)
    assert not collector.running
    assert collector.status == "Разрешите сбор активности"


def test_suspend_notification_closes_now_and_resume_starts_fresh(tmp_path):
    collector, store, clock, _, _ = setup(tmp_path)
    collector.tick()
    collector.api.token = "token"
    collector.tick()
    clock.advance(4)
    collector.system_suspend()
    interval = store.all()[0]["event"]
    assert interval["end_reason"] == "system_sleep"
    assert interval["ended_at"].endswith("04.000Z")
    clock.advance(300)
    collector.tick()
    assert collector.current_id is None
    collector.system_resume()
    collector.tick()
    assert collector.started == clock.now()


def test_400_422_isolate_rejected_rows(tmp_path):
    collector, store, clock, _, api = setup(tmp_path)
    api.token = "token"
    api.send = lambda events, timeout=None: (_ for _ in ()).throw(ApiError(400, {
        "code": "invalid_event", "event_errors": [{"index": 0, "message": "bad target"}]
    }))
    event = {"interval_id": str(uuid.uuid4()), "collector_id": store.collector_id,
             "source": "windows_agent", "target_type": "application", "target_id": "x.exe",
             "measurement_basis": "windows_foreground_process", "started_at": "2026-01-01T00:00:00Z",
             "ended_at": "2026-01-01T00:00:01Z", "end_reason": "target_closed"}
    store.add(event)
    collector.flush()
    assert store.all() == []
    assert store.dropped_count == 1


def test_offline_send_keeps_queue_and_collection_running(tmp_path):
    collector, store, clock, probe, api = setup(tmp_path)
    api.token = "token"
    collector.tick()
    clock.advance(10)
    probe.active = Foreground("calc.exe", "Calculator")
    api.send = lambda events, timeout=None: (_ for _ in ()).throw(OSError("offline"))
    collector.tick()
    assert collector.running
    assert len(store.pending()) == 1
    assert store.pending()[0]["end_reason"] == "target_changed"
    wait_for_sender(collector)
    assert api.connected is False
    assert collector.status == "Сбор активен"


def test_revoked_session_discards_current_and_queued_activity(tmp_path):
    collector, store, clock, probe, api = setup(tmp_path)
    api.token = "token"
    collector.tick()
    clock.advance(10)
    probe.active = Foreground("calc.exe", "Calculator")
    api.send = lambda events, timeout=None: (_ for _ in ()).throw(ApiError(401, {
        "code": "session_invalid", "message": "Session revoked",
    }))
    collector.tick()
    wait_for_sender(collector)
    assert api.token is None
    assert collector.current_id is None
    assert store.all() == []


def test_offline_logout_ends_locally_without_claiming_server_confirmation():
    api = GazeApi("https://example.invalid/api/v1")
    api.token = "token"
    api._request = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("offline"))
    assert api.logout(timeout=0.1) is False
    assert api.token is None


def test_queue_persists_and_respects_size_cap(tmp_path):
    store = QueueStore(tmp_path / "queue.sqlite3")
    event = {"interval_id": str(uuid.uuid4()), "payload": "x" * 10000}
    for _ in range(1100):
        event["interval_id"] = str(uuid.uuid4())
        store.add(event)
    assert store.bytes_on_disk <= 10_000_000
    assert len(QueueStore(tmp_path / "queue.sqlite3").all()) > 0


def test_pause_is_persisted_and_does_not_stop_queue_delivery(tmp_path):
    collector, store, clock, _, api = setup(tmp_path)
    api.token = "token"
    collector.tick()
    clock.advance(10)
    collector.set_paused(True)
    assert store.paused is True
    assert store.all()[0]["event"]["end_reason"] == "collector_stopped"
    collector.tick()
    assert not collector.running
    assert collector.started is None
    wait_for_sender(collector)
    assert api.sent  # pause stops collection, not delivery

    restored = Collector(store, api, FakeProbe(), clock)
    assert restored.paused is True
    restored.tick()
    assert not restored.running
    restored.set_paused(False)
    assert store.paused is False


def test_changed_server_never_receives_saved_token_or_queue(tmp_path):
    collector, store, _, _, api = setup(tmp_path)
    api.token = "old-token"
    store.add({"interval_id": str(uuid.uuid4()), "collector_id": store.collector_id,
               "source": "windows_agent", "target_type": "application", "target_id": "x.exe",
               "measurement_basis": "windows_foreground_process", "started_at": "2026-01-01T00:00:00Z",
               "ended_at": "2026-01-01T00:00:01Z", "end_reason": "target_closed"})
    api.base_url = "https://other.example"
    collector.flush()
    assert api.sent == []
    assert len(store.pending()) == 1


def test_pause_survives_logout_and_login_on_another_server(tmp_path):
    collector, store, clock, probe, api = setup(tmp_path)
    collector.login("password")
    collector.tick()
    clock.advance(10)
    collector.set_paused(True)
    assert collector.logout()
    api.base_url = "https://other.example"
    collector.login("password")
    restored = Collector(store, api, probe, clock)
    restored.set_allowed(True)
    clock.advance(10)
    restored.tick()
    assert store.paused and restored.paused
    assert not restored.running and restored.started is None
    restored.set_paused(False)
    restored.tick()
    assert restored.running


def test_language_switch_updates_window_title_and_field_labels():
    class Label:
        def __init__(self):
            self.text = None
            self.options = {}

        def configure(self, **kwargs):
            self.options.update(kwargs)
            if "text" in kwargs:
                self.text = kwargs["text"]

    class Password:
        def cget(self, name):
            assert name == "show"
            return "•"

    class Window:
        def title(self, value):
            self.caption = value

    class Variable:
        value = "ru"

        def get(self):
            return self.value

    app = GazeWindow.__new__(GazeWindow)
    app.language = Variable()
    app.root = Window()
    app.labels = [(Label(), "Server address", "Адрес сервера"),
                  (Label(), "Password", "Пароль")]
    app.languages = {"en": Label(), "ru": Label()}
    app.password, app.reveal = Password(), Label()
    app.pause_button = Label()
    app.collector = type("Collector", (), {"paused": False})()
    app.t = lambda value: GazeWindow.TEXT[app.language.get()].get(value, value)
    app._rebuild_labels()
    assert app.root.caption == "Агент Gaze для Windows"
    assert [widget.text for widget, _, _ in app.labels] == ["Адрес сервера", "Пароль"]
    app.language.value = "en"
    app._rebuild_labels()
    assert app.root.caption == "Gaze Windows agent"
    assert [widget.text for widget, _, _ in app.labels] == ["Server address", "Password"]
    assert default_language() in ("en", "ru")
