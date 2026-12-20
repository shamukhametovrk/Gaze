"""Exercise the Windows collector logic against a running Gaze API."""

import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows_agent.agent import Collector
from windows_agent.api import ApiError, GazeApi
from windows_agent.platform_win import Foreground
from windows_agent.store import QueueStore


class Probe:
    active = Foreground("gaze-smoke.exe", "Gaze smoke")

    def foreground(self):
        return self.active

    def locked(self):
        return False


class Clock:
    wall = 1_767_225_600.0
    mono = 100.0

    def now(self):
        return self.wall

    def monotonic(self):
        return self.mono

    def advance(self, seconds):
        self.wall += seconds
        self.mono += seconds


with tempfile.TemporaryDirectory() as folder:
    store = QueueStore(Path(folder) / "queue.sqlite3")
    api = GazeApi(os.environ.get("GAZE_API_URL", "http://127.0.0.1:8000"))
    probe, clock = Probe(), Clock()
    agent = Collector(store, api, probe, clock)
    try:
        agent.login(os.environ["INITIAL_PASSWORD"])
        agent.set_allowed(True)
        agent.tick()
        sent_id = agent.current_id
        clock.advance(10)
        probe.active = Foreground("gaze-smoke-next.exe", "Gaze smoke next")
        agent.tick()
        deadline = time.monotonic() + 10
        while agent.sender_active and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not agent.sender_active
        assert store.pending() == []
        unfinished_id = agent.current_id
        queued_id = str(uuid.uuid4())
        store.add({
            "interval_id": queued_id, "collector_id": store.collector_id,
            "source": "windows_agent", "target_type": "application",
            "target_id": "gaze-smoke-queued.exe",
            "measurement_basis": "windows_foreground_process",
            "started_at": "2026-01-01T00:00:20Z",
            "ended_at": "2026-01-01T00:00:21Z", "end_reason": "target_changed",
        })
        old_token = api.token
        assert agent.logout()
        assert api.token is None
        assert agent.current_id is None and store.all() == []
        api.token = old_token
        try:
            api._request("GET", "/activity-intervals?from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z")
        except ApiError as error:
            assert error.status == 401
        else:
            raise AssertionError("Revoked session still has access")
        finally:
            api.token = None
        agent.login(os.environ["INITIAL_PASSWORD"])
        agent.flush()
        _, page = api._request(
            "GET", "/activity-intervals?from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z"
            f"&collector_id={store.collector_id}"
        )
        ids = {item["interval_id"] for item in page["items"]}
        assert sent_id in ids and unfinished_id not in ids and queued_id not in ids
        assert agent.logout()
    finally:
        store.close()
print("Windows collector smoke test passed")
