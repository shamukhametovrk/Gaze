"""Opt-in integration tests against a disposable ClickHouse database."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import activity
from app.activity_models import ActivityIntervalInput
from app.auth import get_current_session


@pytest.fixture
def clickhouse(tmp_path):
    endpoint = os.environ.get("TEST_CLICKHOUSE_URL")
    if not endpoint:
        pytest.skip("Set TEST_CLICKHOUSE_URL to run ClickHouse integration tests")
    from clickhouse_connect.driver.exceptions import DatabaseError
    settings = SimpleNamespace(clickhouse_url=endpoint, clickhouse_db="default",
                               clickhouse_user="default", clickhouse_password="",
                               database_url=str(tmp_path / "auth.sqlite3"))
    admin = activity._client(settings)
    name = "gaze_test_" + uuid4().hex
    admin.command(f"CREATE DATABASE {name} ENGINE = Atomic")
    settings.clickhouse_db = name
    client = None
    try:
        yield settings, lambda: activity.init_activity_db(settings)
    finally:
        if client:
            client.close()
        admin.command(f"DROP DATABASE IF EXISTS {name} SYNC")
        admin.close()


def make_event():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return ActivityIntervalInput(interval_id=uuid4(), collector_id=uuid4(), source="android",
                                 target_type="application", target_id="com.example",
                                 measurement_basis="android_app_foreground", started_at=start,
                                 ended_at=start + timedelta(seconds=60), end_reason="periodic_flush",
                                 revision=1)


def test_revisions_and_concurrent_conflicts(clickhouse):
    settings, initialize = clickhouse
    store = initialize()
    try:
        first = make_event()
        final = first.model_copy(update={"revision": 3, "ended_at": first.started_at + timedelta(hours=2),
                                         "end_reason": "day_boundary"})
        middle = first.model_copy(update={"revision": 2, "ended_at": first.started_at + timedelta(hours=1)})
        assert activity._save_versions(store, settings, [final]) == []
        assert activity._save_versions(store, settings, [middle, first]) == []
        assert activity._save_versions(store, settings, [first, final]) == []
        assert activity._save_versions(store, settings, [first.model_copy(update={"target_id": "other"})])
        assert activity._save_versions(store, settings, [final.model_copy(update={"revision": 4})])
        assert activity._save_versions(store, settings, [middle.model_copy(update={"ended_at": first.started_at})])
        app = FastAPI()
        app.include_router(activity.router)
        app.dependency_overrides[get_current_session] = lambda: {"client_type": "web"}
        app.state.activity_client = store
        http = TestClient(app)
        params = {"from": "2026-01-01T01:30:00Z", "to": "2026-01-01T02:30:00Z"}
        for merge in (False, True):
            if merge:
                store.command("OPTIMIZE TABLE activity_intervals FINAL")
            page = http.get("/activity-intervals", params=params)
            assert page.status_code == 200
            assert [item["revision"] for item in page.json()["items"]] == [3]
            assert http.get("/activity-intervals", params={**params, "end_reason": "periodic_flush"}).json()["items"] == []
        competing = make_event()
        changed = competing.model_copy(update={"target_id": "other"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda item: activity._save_versions(store, settings, [item]),
                                    [competing, changed]))
        assert sorted(bool(result) for result in results) == [False, True]
    finally:
        store.close()


def test_legacy_migration(clickhouse):
    settings, initialize = clickhouse
    store = activity._client(settings)
    try:
        store.command("""CREATE TABLE activity_intervals (
            interval_id UUID, collector_id UUID, source LowCardinality(String),
            target_type LowCardinality(String), target_id String, measurement_basis LowCardinality(String),
            started_at DateTime64(6, 'UTC'), ended_at DateTime64(6, 'UTC'),
            end_reason LowCardinality(String), received_at DateTime64(6, 'UTC')
        ) ENGINE = ReplacingMergeTree(received_at) ORDER BY interval_id""")
        event = make_event()
        record = event.model_dump(exclude={"revision"})
        record["received_at"] = event.ended_at
        store.insert("activity_intervals", [[record[field] for field in activity._FIELDS[:-1]]],
                     column_names=list(activity._FIELDS[:-1]))
        migrated = initialize()
        try:
            assert migrated.command("SELECT revision FROM activity_intervals FINAL") == 0
            assert activity._save_versions(migrated, settings, [event])
        finally:
            migrated.close()
        initialize().close()
    finally:
        store.close()


def test_versioned_parquet_round_trip(clickhouse, tmp_path, monkeypatch):
    from deploy import backup_cli, backup_history

    settings, initialize = clickhouse
    store = initialize()
    try:
        first = make_event()
        last = first.model_copy(update={"revision": 40, "ended_at": first.started_at + timedelta(minutes=40),
                                        "end_reason": "target_changed"})
        assert not activity._save_versions(store, settings, [last, first])
        path = tmp_path / "activity.parquet"
        monkeypatch.setattr(backup_cli, "_database", lambda: settings.clickhouse_db)
        monkeypatch.setattr(backup_cli, "_sql", lambda sql: str(store.command(sql)))
        monkeypatch.setattr(backup_cli, "_stream_sql",
                            lambda sql, destination: destination.write_bytes(store.raw_query(sql)))
        backup_cli._parquet_backup(path)
        assert backup_history.validate_history(path, 2) == 1
        store.command(f"CREATE TABLE restored {backup_history.TABLE_DEFINITION}")
        store.raw_insert("restored", column_names=list(backup_history.VERSIONED_FIELDS),
                         insert_block=path.read_bytes(), fmt="Parquet")
        assert store.query("SELECT revision, dateDiff('second', started_at, ended_at) FROM restored").result_rows == [(40, 2400)]
    finally:
        store.close()


@pytest.mark.parametrize("committed", [False, True])
def test_reset_after_streaming_insert_keeps_exactly_one_copy(clickhouse, monkeypatch, committed):
    """Lose the connection after consuming the body, before or after commit."""
    from urllib3.exceptions import ProtocolError

    settings, initialize = clickhouse
    store = initialize()
    original = store.http.request
    reset = False

    def request(method, url, **kwargs):
        nonlocal reset
        body = kwargs.get("body")
        if not reset and hasattr(body, "__next__"):
            reset = True
            if committed:
                response = original(method, url, **kwargs)
                assert response.status == 200
                response.close()
            else:
                assert b"".join(body)
            try:
                raise ConnectionResetError()
            except ConnectionResetError as exc:
                raise ProtocolError("connection reset") from exc
        return original(method, url, **kwargs)

    try:
        monkeypatch.setattr(store.http, "request", request)
        items = [make_event(), make_event()]
        assert activity._save_versions(store, settings, items) == []
        assert reset
        rows = store.query("SELECT interval_id FROM activity_intervals").result_rows
        assert sorted(row[0] for row in rows) == sorted(item.interval_id for item in items)
    finally:
        store.close()
