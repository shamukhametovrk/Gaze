import sqlite3
import time

import pytest

from windows_agent.store import QueueStore


@pytest.mark.parametrize("restart", [False, True])
def test_busy_queue_is_cleaned_before_reuse(tmp_path, restart):
    path = tmp_path / "queue.sqlite3"
    store = QueueStore(path)
    store.add({"interval_id": "previous-session"})
    store.set_server_url("https://gaze.example")
    store.set_paused(True)
    other = sqlite3.connect(path)
    try:
        other.execute("BEGIN IMMEDIATE")
        start = time.monotonic()
        assert store.clear_session() is False
        assert time.monotonic() - start < 3
        with pytest.raises(RuntimeError, match="locked"):
            store.finish_session_cleanup()
    finally:
        other.close()
    if restart:
        store.close()
        store = QueueStore(path)
    else:
        store.finish_session_cleanup()
    assert store.pending() == []
    assert store.server_url is None
    assert store.paused
    store.close()


def test_busy_exit_revokes_locally_without_contacting_server(tmp_path):
    from types import SimpleNamespace
    from windows_agent.agent import Collector

    path = tmp_path / "queue.sqlite3"
    store = QueueStore(path)
    store.add({"interval_id": "previous-session"})
    api = SimpleNamespace(token="old", base_url="https://gaze.example",
                          logout=lambda **kwargs: pytest.fail("unexpected server request"))
    store.set_server_url(api.base_url)
    collector = Collector(store, api, probe=object())
    other = sqlite3.connect(path)
    try:
        other.execute("BEGIN IMMEDIATE")
        assert collector.logout() is False
        assert api.token is None
        with pytest.raises(RuntimeError, match="locked"):
            collector.login("ignored")
    finally:
        other.close()
    collector.tick()
    assert not store.pending()
    store.close()


@pytest.mark.parametrize("lock", ["BEGIN IMMEDIATE", "BEGIN"])
def test_logout_does_not_wait_for_sqlite_and_retries_before_login(tmp_path, lock):
    from types import SimpleNamespace
    from windows_agent.agent import Collector

    path = tmp_path / "queue.sqlite3"
    store = QueueStore(path)
    store.add({"interval_id": "old"})
    api = SimpleNamespace(token="old", base_url="https://gaze.example",
                          logout=lambda **kwargs: pytest.fail("unexpected server request"))
    store.set_server_url(api.base_url)
    collector = Collector(store, api, probe=object())
    other = sqlite3.connect(path)
    try:
        other.execute(lock)
        other.execute("SELECT * FROM events").fetchall()
        start = time.monotonic()
        assert collector.logout(deadline=start + 0.1) is False
        assert time.monotonic() - start < 0.3
        assert api.token is None
        assert store._cleanup_marker.exists()
        with pytest.raises(RuntimeError, match="locked"):
            collector.login("password")
    finally:
        other.close()
    store.close()
    reopened = QueueStore(path)
    assert reopened.pending() == []
    assert reopened.server_url is None
    assert not reopened._cleanup_marker.exists()
    reopened.close()


def test_marker_write_failure_does_not_keep_session_alive(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from windows_agent.agent import Collector

    path = tmp_path / "queue.sqlite3"
    store = QueueStore(path)
    store.add({"interval_id": "old"})
    api = SimpleNamespace(token="old", base_url="https://gaze.example",
                          logout=lambda **kwargs: pytest.fail("unexpected server request"))
    collector = Collector(store, api, probe=object())
    other = sqlite3.connect(path)
    try:
        other.execute("BEGIN IMMEDIATE")
        with monkeypatch.context() as patch:
            def unavailable(*args, **kwargs):
                raise PermissionError("marker unavailable")
            patch.setattr(type(path), "touch", unavailable)
            assert not collector.logout()
            assert api.token is None
            with pytest.raises(RuntimeError, match="locked"):
                collector.login("ignored")
        other.rollback()
        store.finish_session_cleanup()
        assert not store.pending()
    finally:
        other.close()
        store.close()


@pytest.mark.parametrize("lock", ["BEGIN IMMEDIATE", "BEGIN EXCLUSIVE"])
def test_logout_retries_cleanup_before_revocation(tmp_path, lock):
    from types import SimpleNamespace
    from windows_agent.agent import Collector

    path = tmp_path / "queue.sqlite3"
    store = QueueStore(path)
    store.set_server_url("https://gaze.example")
    calls = []

    def revoke(timeout):
        calls.append((store.all(), store.active_event(), store.server_url, timeout))
        return True

    api = SimpleNamespace(token="old", base_url=store.server_url, logout=revoke)
    collector = Collector(store, api, probe=object())
    store.add({"interval_id": "old", "revision": 1}, active=True)
    other = sqlite3.connect(path)
    try:
        other.execute(lock)
        deadline = time.monotonic() + 1
        collector.begin_logout(deadline)
        assert not api.token and store._cleanup_marker.exists()
        other.rollback()
        assert collector.logout()
        assert len(calls) == 1
        rows, active, server, timeout = calls[0]
        assert (rows, active, server) == ([], None, None)
        assert 0 < timeout <= 1
        assert not store._cleanup_marker.exists()
    finally:
        other.close()
        store.close()
