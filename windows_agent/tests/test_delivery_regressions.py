from datetime import datetime
import threading
import time
import uuid

import pytest

from windows_agent.agent import Collector
from windows_agent.api import ApiError
from windows_agent.platform_win import Foreground
from windows_agent.store import QueueStore


class DeliveryApi:
    base_url = "https://gaze.example"
    connected = True

    def __init__(self):
        self.token = "session"
        self.requests = []
        self.on_send = lambda events: None
        self.on_logout = lambda: True

    def send(self, events, timeout=None):
        self.requests.append([event["interval_id"] for event in events])
        self.on_send(events)

    def logout(self, timeout=3):
        try:
            return self.on_logout()
        finally:
            self.token = None

    def login(self, password, collector_id):
        self.token = "next-session"


class Probe:
    def foreground(self):
        return Foreground("test.exe", "Test")

    def locked(self):
        return False


def setup_queue(tmp_path, count=6):
    store = QueueStore(tmp_path / "queue.sqlite3")
    store.set_server_url(DeliveryApi.base_url)
    api = DeliveryApi()
    collector = Collector(store, api, Probe())
    events = [
        {"interval_id": str(uuid.uuid4()), "collector_id": store.collector_id,
         "source": "windows_agent", "target_type": "application",
         "target_id": f"private-{index}.exe",
         "measurement_basis": "windows_foreground_process",
         "started_at": "2026-01-01T00:00:00Z", "ended_at": "2026-01-01T00:00:01Z",
         "end_reason": "target_changed"}
        for index in range(count)
    ]
    for event in events:
        store.add(event)
    return collector, store, api, events


@pytest.mark.parametrize("status", [400, 422])
def test_unindexed_rejections_split_and_preserve_good_intervals(tmp_path, status):
    collector, store, api, events = setup_queue(tmp_path)
    bad = {events[1]["interval_id"], events[4]["interval_id"]}
    accepted = []

    def send(batch):
        if any(event["interval_id"] in bad for event in batch):
            raise ApiError(status, {"code": "invalid_event", "message": "invalid data"})
        accepted.extend(event["interval_id"] for event in batch)

    api.on_send = send
    collector.flush()
    assert store.all() == []
    assert len(accepted) == len(set(accepted)) == 4
    assert set(accepted) == {event["interval_id"] for event in events} - bad
    assert store.dropped_count == 2
    log = store.rejection_log()
    assert {row["interval_id"] for row in log} == bad
    for row in log:
        datetime.fromisoformat(row["rejected_at"].replace("Z", "+00:00"))
        assert row["reason"]
        assert "private-" not in str(row)
    store.close()
    reopened = QueueStore(tmp_path / "queue.sqlite3")
    assert reopened.dropped_count == 2
    assert reopened.rejection_log() == log
    reopened.close()


def test_indexed_rejection_retries_only_remaining_records(tmp_path):
    collector, store, api, events = setup_queue(tmp_path, 3)

    def send(batch):
        if len(batch) == 3:
            raise ApiError(422, {"code": "validation_error", "event_errors": [
                {"index": 0, "message": "bad time"}, {"index": 2, "message": "bad source"},
            ]})

    api.on_send = send
    collector.flush()
    assert api.requests == [
        [event["interval_id"] for event in events],
        [events[1]["interval_id"]],
    ]
    assert store.all() == []
    assert store.dropped_count == 2
    assert {row["reason"] for row in store.rejection_log()} == {"bad time", "bad source"}
    store.close()


def test_network_failure_during_split_preserves_unconfirmed_rows(tmp_path):
    collector, store, api, events = setup_queue(tmp_path, 4)
    bad_id = events[0]["interval_id"]
    accepted = []

    def send(batch):
        ids = [event["interval_id"] for event in batch]
        if len(batch) == 4:
            raise ApiError(400, {"code": "invalid_event", "message": "invalid data"})
        if len(batch) == 2 and ids[0] == events[2]["interval_id"]:
            raise OSError("offline")
        if bad_id in ids:
            raise ApiError(400, {"code": "invalid_event", "message": "invalid data"})
        accepted.extend(ids)

    api.on_send = send
    collector.flush()
    assert store.dropped_count == 1
    assert [event["interval_id"] for event in store.pending()] == [
        event["interval_id"] for event in events[2:]
    ]
    assert accepted == [events[1]["interval_id"]]
    store.close()
    store = QueueStore(tmp_path / "queue.sqlite3")
    collector = Collector(store, api)
    api.on_send = lambda batch: accepted.extend(event["interval_id"] for event in batch)
    collector.flush()
    assert accepted == [event["interval_id"] for event in events[1:]]
    assert store.all() == []
    assert store.dropped_count == 1
    store.close()


@pytest.mark.parametrize("offline", [False, True])
def test_logout_clears_before_server_request_without_sending(tmp_path, offline):
    collector, store, api, events = setup_queue(tmp_path)
    collector.set_allowed(True)
    collector.last_send = time.monotonic()
    collector.tick()
    assert collector.current_id is not None
    calls = []

    def logout():
        calls.append(True)
        assert store.all() == []
        assert collector.current_id is None
        if offline:
            raise OSError("offline")
        return True

    # GazeApi.logout converts transport failures to False.
    def safe_logout():
        try:
            return logout()
        except OSError:
            return False

    api.on_logout = safe_logout
    assert collector.logout() is (not offline)
    assert calls == [True]
    assert api.requests == []
    assert api.token is None
    collector.login("password")
    collector.flush()
    assert api.requests == []
    store.close()


def test_logout_does_not_wait_for_or_apply_inflight_send(tmp_path):
    collector, store, api, events = setup_queue(tmp_path, 1)
    started, release = threading.Event(), threading.Event()

    def send(batch):
        started.set()
        assert release.wait(5)
        raise ApiError(401, {"code": "session_invalid"})

    api.on_send = send
    sender = threading.Thread(target=collector.flush)
    sender.start()
    assert started.wait(1)
    try:
        begin = time.monotonic()
        assert collector.logout()
        assert time.monotonic() - begin < 3.2
        assert store.all() == []
        collector.login("password")
        store.add({**events[0], "interval_id": str(uuid.uuid4())})
    finally:
        release.set()
        sender.join(2)
    assert not sender.is_alive()
    assert api.token == "next-session"
    assert len(store.pending()) == 1
    assert len(api.requests) == 1
    store.close()


def test_logout_deadline_bounds_unresponsive_server_and_allows_next_login(tmp_path):
    collector, store, api, _ = setup_queue(tmp_path)
    started, release = threading.Event(), threading.Event()

    def logout():
        started.set()
        release.wait(2)
        return True

    api.on_logout = logout
    try:
        begin = time.monotonic()
        assert collector.logout(deadline=begin + 0.1) is False
        assert time.monotonic() - begin < 0.8
        assert started.is_set()
        assert store.all() == [] and api.token is None
        collector.login("password")
    finally:
        release.set()
    assert api.token == "next-session"
    store.close()


def test_expired_logout_deadline_does_not_start_request(tmp_path):
    collector, store, api, _ = setup_queue(tmp_path)
    calls = []
    api.on_logout = lambda: calls.append(True)
    assert collector.logout(deadline=time.monotonic() - 1) is False
    assert calls == []
    assert store.all() == [] and api.token is None
    store.close()

@pytest.mark.parametrize("status, body", [
    (400, {"message": "Proxy failure"}),
    (422, {"code": "validation_error", "event_errors": []}),
    (400, {"code": "invalid_event", "event_errors": [{"index": 99}]}),
])
def test_request_error_does_not_discard_activity(tmp_path, status, body):
    collector, store, api, events = setup_queue(tmp_path, 2)

    def fail(batch):
        raise ApiError(status, body)

    api.on_send = fail
    collector.flush()
    assert len(api.requests) == 1
    assert store.pending() == events
    assert store.dropped_count == 0
    assert not store.rejection_log()
    store.close()
