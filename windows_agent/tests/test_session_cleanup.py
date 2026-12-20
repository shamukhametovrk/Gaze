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
