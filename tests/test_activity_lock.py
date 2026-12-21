from __future__ import annotations

import multiprocessing
import threading
from types import SimpleNamespace
from uuid import UUID

from backend.app.activity import _activity_lock


def item(value: int):
    return SimpleNamespace(interval_id=UUID(int=value))


def _hold_lock(database_url: str, interval_id: int, entered, release):
    with _activity_lock(SimpleNamespace(database_url=database_url), [item(interval_id)]):
        entered.set()
        release.wait(5)


def test_independent_ids_can_hold_locks_concurrently(tmp_path):
    database_url = str(tmp_path / "app.sqlite")
    entered = [threading.Event(), threading.Event()]
    release = threading.Event()
    threads = [threading.Thread(target=_hold_lock,
                                args=(database_url, interval_id, entered[index], release))
               for index, interval_id in enumerate((1, 2))]
    for thread in threads:
        thread.start()
    try:
        assert all(event.wait(1) for event in entered)
    finally:
        release.set()
        for thread in threads:
            thread.join(2)
    assert not any(thread.is_alive() for thread in threads)


def test_overlapping_batches_serialize(tmp_path):
    database_url = str(tmp_path / "app.sqlite")
    entered = threading.Event()
    release = threading.Event()
    second_entered = threading.Event()

    def worker(ids, signal):
        with _activity_lock(SimpleNamespace(database_url=database_url), [item(i) for i in ids]):
            signal.set()
            if signal is entered:
                release.wait(5)

    first = threading.Thread(target=worker, args=([11, 12], entered))
    second = threading.Thread(target=worker, args=([12, 13], second_entered))
    first.start()
    assert entered.wait(1)
    second.start()
    try:
        assert not second_entered.wait(0.15)
    finally:
        release.set()
        first.join(2)
        second.join(2)
    assert second_entered.is_set()


def test_lock_is_shared_between_processes(tmp_path):
    database_url = str(tmp_path / "app.sqlite")
    ctx = multiprocessing.get_context("spawn")
    entered, release = ctx.Event(), ctx.Event()
    process = ctx.Process(target=_hold_lock, args=(database_url, 21, entered, release))
    process.start()
    try:
        assert entered.wait(5)
        acquired = threading.Event()
        waiter = threading.Thread(target=_hold_lock, args=(database_url, 21, acquired, release))
        waiter.start()
        try:
            assert not acquired.wait(0.15)
        finally:
            release.set()
            waiter.join(5)
        assert acquired.is_set()
    finally:
        release.set()
        process.join(5)
        if process.is_alive():
            process.terminate()
            process.join()
    assert process.exitcode == 0
