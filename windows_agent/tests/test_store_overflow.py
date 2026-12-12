import uuid

from windows_agent.store import QueueStore


def test_overflow_evictions_are_counted_and_survive_restart(tmp_path):
    path = tmp_path / "queue.sqlite3"
    store = QueueStore(path)
    for index in range(60):
        store.add({"interval_id": str(uuid.uuid4()), "payload": f"{index}:" + "x" * 200_000})

    dropped = store.dropped_count
    assert dropped > 0
    assert store.bytes_on_disk <= 10_000_000
    assert store.pending()[-1]["payload"].startswith("59:")
    store.close()

    reopened = QueueStore(path)
    assert reopened.dropped_count == dropped
    assert reopened.pending()[-1]["payload"].startswith("59:")
    reopened.close()
