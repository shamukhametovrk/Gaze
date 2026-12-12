import threading
import time
import uuid

from windows_agent.agent import Collector
from windows_agent.api import ApiError
from windows_agent.platform_win import Foreground
from windows_agent.store import QueueStore


class Probe:
    def __init__(self):
        self.active = Foreground("first.exe", "First")

    def foreground(self):
        return self.active

    def locked(self):
        return False


class Clock:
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


class Api:
    base_url = "https://gaze.example"
    connected = True

    def __init__(self):
        self.token = "old-token"

    def login(self, password, collector_id):
        self.token = "new-token"

    def logout(self, timeout=3):
        self.token = None
        return True


class FastTimeoutClock(Clock):
    def monotonic(self):
        # Exercise the logout timeout path without sleeping for three real seconds.
        self.mono += 4
        return self.mono


def event(store, target):
    return {"interval_id": str(uuid.uuid4()), "collector_id": store.collector_id,
            "source": "windows_agent", "target_type": "application", "target_id": target,
            "measurement_basis": "windows_foreground_process",
            "started_at": "2026-01-01T00:00:00Z", "ended_at": "2026-01-01T00:00:01Z",
            "end_reason": "target_changed"}


def wait_until(predicate):
    deadline = time.monotonic() + 2
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert predicate()


def test_slow_send_does_not_block_foreground_sampling(tmp_path):
    store = QueueStore(tmp_path / "queue.sqlite3")
    store.set_server_url("https://gaze.example")
    api, probe, clock = Api(), Probe(), Clock()
    sending, release = threading.Event(), threading.Event()
    def send(events, timeout=None):
        sending.set()
        assert release.wait(2)
    api.send = send
    collector = Collector(store, api, probe, clock)
    collector.set_allowed(True)
    collector.tick()
    clock.advance(10)
    probe.active = Foreground("second.exe", "Second")
    collector.tick()
    assert sending.wait(1)

    clock.advance(1)
    probe.active = Foreground("third.exe", "Third")
    started = time.monotonic()
    collector.tick()
    assert time.monotonic() - started < 0.25
    assert [row["event"]["end_reason"] for row in store.all()] == ["target_changed", "target_changed"]
    release.set()
    wait_until(lambda: not collector.sender_active)
    store.close()


def test_old_invalid_session_response_cannot_clear_queue_after_new_login(tmp_path):
    store = QueueStore(tmp_path / "queue.sqlite3")
    store.set_server_url("https://gaze.example")
    api = Api()
    started, release = threading.Event(), threading.Event()
    def send(events, timeout=None):
        started.set()
        assert release.wait(2)
        raise ApiError(401, {"code": "session_invalid"})
    api.send = send
    collector = Collector(store, api, Probe(), FastTimeoutClock())
    old_event = event(store, "old.exe")
    store.add(old_event)

    sender = threading.Thread(target=collector.flush)
    sender.start()
    assert started.wait(1)
    assert collector.logout() is False  # sender is stuck; local sign-out remains bounded
    assert api.token is None and store.all() == []
    collector.login("password")
    store.add(event(store, "new.exe"))
    release.set()
    sender.join(2)
    assert not sender.is_alive()
    assert api.token == "new-token"
    assert {row["event"]["target_id"] for row in store.all()} == {"new.exe"}
    store.close()
