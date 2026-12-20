import uuid

import windows_agent.store as store_module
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


def test_full_database_keeps_newest_intervals_in_fifo_order(tmp_path, monkeypatch):
    # Exercise the last usable SQLite page without writing 10 MB per test.
    monkeypatch.setattr(store_module, "MAX_BYTES", 32 * 4096 + 1000)
    path = tmp_path / "queue.sqlite3"
    store = QueueStore(path)
    for index in range(50):
        store.add({"interval_id": str(index), "payload": "x" * 6000})
    rows = store.all()
    ids = [int(row["interval_id"]) for row in rows]
    assert len(ids) >= 10
    assert ids == list(range(50 - len(ids), 50))
    assert store.dropped_count == 50 - len(ids)
    assert store.bytes_on_disk <= store_module.MAX_BYTES
    store.close()


def test_rejection_under_pressure_removes_only_rejected_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_BYTES", 32 * 4096 + 1000)
    store = QueueStore(tmp_path / "queue.sqlite3")
    for index in range(140):
        store.add({"interval_id": str(index), "payload": "x" * 900})
    ids_before = [row["interval_id"] for row in store.all()]
    dropped_before = store.dropped_count
    store.reject({ids_before[0]: "first rejection"})
    store.reject({key: "r" * 1024 for key in ids_before[-4:]})
    rows = store.all()
    ids_after = [row["interval_id"] for row in rows]
    rejected = {ids_before[0], *ids_before[-4:]}
    assert ids_after == [item for item in ids_before if item not in rejected]
    assert all(row["state"] == "pending" for row in rows)
    assert store.dropped_count == dropped_before + len(rejected)
    assert {row["interval_id"] for row in store.rejection_log()} == rejected
    assert store.bytes_on_disk <= store_module.MAX_BYTES
    store.close()


def test_reopen_compacts_oversized_legacy_database(tmp_path, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_BYTES", 256 * 1024)
    path = tmp_path / "queue.sqlite3"
    store = QueueStore(path)
    for index in range(35):
        store.add({"interval_id": str(index), "payload": "x" * 6000})
    # Simulate the queue format used by older agents.
    store.db.execute("UPDATE events SET state='rejected', reason='invalid' WHERE interval_id='34'")
    store.db.commit()
    store.close()

    monkeypatch.setattr(store_module, "MAX_BYTES", 64 * 1024 + 1000)
    assert path.stat().st_size > store_module.MAX_BYTES
    reopened = QueueStore(path)
    rows = reopened.all()
    ids = [int(row["interval_id"]) for row in rows]
    assert ids == list(range(34 - len(ids), 34))
    assert 0 < len(ids) < 35
    assert all(row["state"] == "pending" for row in rows)
    assert reopened.dropped_count == 35 - len(ids)
    assert any(row["interval_id"] == "34" and row["reason"] == "invalid"
               for row in reopened.rejection_log())
    assert reopened.bytes_on_disk <= store_module.MAX_BYTES
    assert reopened.db.execute("PRAGMA max_page_count").fetchone()[0] == store_module.MAX_BYTES // reopened.page_size
    reopened.close()
