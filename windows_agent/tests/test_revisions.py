from datetime import datetime, timedelta

from windows_agent.agent import Collector
from windows_agent.store import QueueStore
from windows_agent.tests.test_collector import FakeApi, FakeClock, FakeProbe


def setup_revisions(tmp_path):
    store = QueueStore(tmp_path / "queue.sqlite3")
    api = FakeApi()
    api.token = "token"
    api.interval_revisions = True
    store.set_server_url(api.base_url)
    store.set_capability(api.base_url, True)
    clock = FakeClock()
    collector = Collector(store, api, FakeProbe(), clock)
    collector._schedule_flush = lambda: None
    collector.set_allowed(True)
    collector.tick()
    return collector, store, clock, api


def test_checkpoint_coalesces_and_old_ack_cannot_delete_new_version(tmp_path):
    collector, store, clock, _ = setup_revisions(tmp_path)
    interval = collector.current_id
    clock.advance(60)
    collector.tick()
    snapshot = store.pending()
    assert snapshot[0]["revision"] == 1
    clock.advance(60)
    collector.tick()
    # Sending may already have acknowledged the first checkpoint.
    store.acknowledge_events(snapshot)
    event = store.pending()[0]
    assert event["interval_id"] == interval
    assert event["revision"] == 2
    collector.set_paused(True)
    final = store.pending()[0]
    assert final["revision"] == 3
    assert final["end_reason"] == "collector_stopped"
    assert final["ended_at"] == event["ended_at"]


def test_crash_recovers_checkpoint_without_counting_offline_time(tmp_path):
    collector, store, clock, api = setup_revisions(tmp_path)
    clock.advance(60)
    collector.tick()
    checkpoint = store.active_event()
    store.close()
    reopened = QueueStore(tmp_path / "queue.sqlite3")
    recovered = Collector(reopened, api, FakeProbe(), clock)
    final = reopened.pending()[0]
    assert final["interval_id"] == checkpoint["interval_id"]
    assert final["revision"] == checkpoint["revision"] + 1
    assert final["ended_at"] == checkpoint["ended_at"]
    assert final["end_reason"] == "unknown"
    assert reopened.active_event() is None
    assert recovered.current_id is None


def test_local_midnight_splits_interval(tmp_path):
    collector, store, clock, _ = setup_revisions(tmp_path)
    collector.current_id = collector.started = None
    midnight = datetime.combine(datetime.now().date() + timedelta(days=1), datetime.min.time()).timestamp()
    clock.wall = midnight - 10
    collector.last_wall = clock.wall
    collector.tick()
    first = collector.current_id
    clock.advance(20)
    collector.tick()
    event = store.pending()[0]
    assert event["interval_id"] == first
    assert event["end_reason"] == "day_boundary"
    assert collector.current_id != first
    assert collector.started == midnight

def test_forty_minutes_lost_response_and_final_before_replay(tmp_path):
    collector, store, clock, api = setup_revisions(tmp_path)
    interval = collector.current_id
    deliveries = []
    latest = {}

    def send(events, timeout=None):
        for event in events:
            deliveries.append(dict(event))
            old = latest.get(event["interval_id"])
            if old is None or old["revision"] < event["revision"]:
                latest[event["interval_id"]] = dict(event)
        if len(deliveries) == 1:
            raise OSError("response lost")

    api.send = send
    for _ in range(40):
        clock.advance(60)
        collector.tick()
        collector.flush()
    collector.set_paused(True)
    collector.flush()
    final = latest[interval]
    assert len(latest) == 1
    assert final["revision"] == 41
    assert final["end_reason"] == "collector_stopped"
    from datetime import timezone
    parse = lambda value: datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert (parse(final["ended_at"]) - parse(final["started_at"])).total_seconds() == 2400
    send([deliveries[0], final])
    assert latest[interval] == final
    assert store.pending_count == 0


def test_restored_legacy_session_upgrades_at_next_segment_offline(tmp_path, monkeypatch):
    collector, store, clock, api = setup_revisions(tmp_path)
    api.interval_revisions = False
    collector.revision_mode = False
    store.set_capability(api.base_url, False)
    first = collector.current_id
    clock.advance(20)

    def health(self):
        self.interval_revisions = True
        self.api_url = self.base_url + "/api"
    monkeypatch.setattr(type(api), "check_api_version", health, raising=False)
    collector.refresh_capability()
    assert store.capability(api.base_url)
    clock.advance(40)
    collector.tick()
    assert store.pending()[0]["interval_id"] == first
    assert "revision" not in store.pending()[0]
    clock.advance(60)
    collector.tick()
    assert store.pending()[1]["revision"] == 1
    reopened = QueueStore(tmp_path / "queue.sqlite3")
    restored = Collector(reopened, api, FakeProbe(), clock)
    assert restored.api.interval_revisions
    reopened.close()


def test_legacy_sqlite_migrates_without_changing_id(tmp_path):
    import sqlite3
    import json
    path = tmp_path / "queue.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT, interval_id TEXT UNIQUE NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', reason TEXT NOT NULL DEFAULT '')")
    event = {"interval_id": "original", "end_reason": "periodic_flush"}
    db.execute("INSERT INTO events(interval_id,payload) VALUES(?,?)", ("original", json.dumps(event)))
    db.commit()
    db.close()
    store = QueueStore(path)
    assert store.pending() == [event]
    store.acknowledge_events([event])
    assert store.pending_count == 0
    store.close()
