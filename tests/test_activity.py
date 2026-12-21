from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from clickhouse_connect.driver.binding import bind_query
from clickhouse_connect.driver.exceptions import DatabaseError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import activity
from app.auth import get_current_session


COLLECTOR = uuid4()


class FakeResult:
    def __init__(self, rows):
        self.result_rows = rows


class FakeClickHouse:
    def __init__(self):
        self.inserted = []
        self.query_args = None
        self.closed = False
        self.rows = []

    def command(self, _sql):
        pass

    def insert(self, table, rows, column_names):
        self.inserted.append((table, rows, column_names))

    def query(self, sql, parameters):
        self.query_args = (sql, parameters)
        return FakeResult(self.rows)

    def close(self):
        self.closed = True


@pytest.fixture
def client():
    app = FastAPI()
    app.state.settings = SimpleNamespace(
        clickhouse_url="http://localhost:8123", clickhouse_db="gaze",
        clickhouse_user="default", clickhouse_password="",
    )
    app.include_router(activity.router)
    app.dependency_overrides[get_current_session] = lambda: {"collector_id": COLLECTOR, "client_type": "android"}
    fake = FakeClickHouse()
    app.state.activity_client = fake
    http = TestClient(app)
    http.headers.update({"Authorization": "Bearer test-token"})
    return http, fake


def event(**changes):
    payload = {
        "interval_id": str(uuid4()),
        "collector_id": str(COLLECTOR),
        "source": "android",
        "target_type": "application",
        "target_id": "com.example.app",
        "measurement_basis": "android_app_foreground",
        "started_at": "2026-01-01T10:00:00+03:00",
        "ended_at": "2026-01-01T10:00:10+03:00",
        "end_reason": "periodic_flush",
    }
    payload.update(changes)
    return payload


def test_batch_validates_entire_packet_before_insert(client):
    http, fake = client
    response = http.post("/activity-intervals/batch", json={"events": [event(), event(ended_at="bad")]})
    assert response.status_code == 422
    assert response.json()["event_errors"][0]["index"] == 1
    assert fake.inserted == []


def test_batch_rejects_semantic_error_and_collector_mismatch(client):
    http, fake = client
    response = http.post("/activity-intervals/batch", json={"events": [
        event(ended_at="2026-01-01T10:00:00+03:00"),
        event(collector_id=str(uuid4())),
    ]})
    assert response.status_code == 400
    assert [item["index"] for item in response.json()["event_errors"]] == [0, 1]
    assert fake.inserted == []


def test_batch_rejects_other_collector_type(client):
    http, fake = client
    response = http.post("/activity-intervals/batch", json={"events": [event(
        source="windows_agent", measurement_basis="windows_foreground_process",
    )]})
    assert response.status_code == 400
    assert response.json()["event_errors"][0]["code"] == "invalid_event"
    assert fake.inserted == []


def test_batch_persists_normalized_events_and_returns_204(client):
    http, fake = client
    response = http.post("/activity-intervals/batch", json={"events": [event()]})
    assert response.status_code == 204
    table, rows, columns = fake.inserted[0]
    assert table == "activity_intervals"
    assert columns == list(activity._FIELDS)
    assert rows[0][6].utcoffset() == datetime.now(timezone.utc).utcoffset()
    assert rows[0][6].hour == 7  # converted from the +03:00 input
    assert not fake.closed


def test_list_uses_half_open_overlap_filters_and_keyset_cursor(client):
    http, fake = client
    response = http.get(
        "/activity-intervals",
        params={"from": "2026-01-01T00:00:00Z", "to": "2026-01-02T00:00:00Z", "source": "android"},
    )
    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None}
    sql, params = fake.query_args
    assert "started_at <" in sql and "ended_at >" in sql
    assert "INTERVAL 60 SECOND" not in sql
    assert "ORDER BY revision DESC LIMIT 1 BY interval_id" in sql
    assert params["source"] == "android"


def test_cursor_rejects_tampering_or_changed_filters(client):
    http, _ = client
    response = http.get("/activity-intervals", params={
        "from": "2026-01-01T00:00:00Z", "to": "2026-01-02T00:00:00Z", "cursor": "bad",
    })
    assert response.status_code == 400


def test_datetime64_bindings_preserve_microseconds_across_pages(client):
    http, fake = client
    started = datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=timezone.utc)
    ended = started.replace(microsecond=654321)
    first_id, second_id = UUID(int=1), UUID(int=2)
    def row(interval_id):
        return (interval_id, COLLECTOR, "android", "application", "com.example.app",
                "android_app_foreground", started, ended, "periodic_flush", ended)

    fake.rows = [row(first_id), row(second_id)]
    filters = {"from": "2026-01-01T00:00:00.100001Z",
               "to": "2026-01-01T00:00:00.700002Z", "limit": 1}
    response = http.get("/activity-intervals", params=filters)
    assert response.status_code == 200
    page = response.json()
    assert page["items"][0]["interval_id"] == str(first_id)
    assert page["next_cursor"]
    _, bound = bind_query(*fake.query_args)
    assert bound["param_from"] == "2026-01-01 00:00:00.100001"
    assert bound["param_to"] == "2026-01-01 00:00:00.700002"

    fake.rows = [row(second_id)]
    response = http.get("/activity-intervals", params={**filters, "cursor": page["next_cursor"]})
    assert response.status_code == 200
    assert response.json()["items"][0]["interval_id"] == str(second_id)
    assert response.json()["next_cursor"] is None
    sql, params = fake.query_args
    _, bound = bind_query(sql, params)
    assert bound["param_last_started"] == "2026-01-01 00:00:00.123456"
    assert bound["param_last_id"] == str(first_id)


def test_current_schema_is_not_migrated(monkeypatch):
    fake = FakeClickHouse()
    commands = []

    def command(sql):
        commands.append(sql)
        if sql.startswith("SHOW CREATE"):
            return "revision UInt64"

    fake.command = command
    monkeypatch.setattr(activity, "_client", lambda _: fake)
    for _ in range(2):
        assert activity.init_activity_db(None) is fake
    assert not any("EXCHANGE TABLES" in sql for sql in commands)
    assert "ORDER BY (ended_at, started_at, interval_id, revision)" in activity._CREATE_TABLE
    assert "ORDER BY (interval_id, revision)" in activity._CREATE_TABLE
    assert not fake.closed


def test_client_closed_on_failed_projection_setup(monkeypatch):
    fake = FakeClickHouse()

    def command(sql):
        if sql.startswith("SHOW CREATE"):
            return ""
        if "EXCHANGE TABLES" in sql:
            raise RuntimeError("DDL failure")
        if sql.startswith("SELECT count()"):
            return 0

    fake.command = command
    monkeypatch.setattr(activity, "_client", lambda _: fake)
    with pytest.raises(RuntimeError, match="DDL failure"):
        activity.init_activity_db(None)
    assert fake.closed


@pytest.mark.parametrize(("message", "attempts"), [
    ("Code: 62. DB::Exception: Empty query. (SYNTAX_ERROR)", 2),
    ("Code: 62. DB::Exception: Syntax error.", 1),
])
def test_insert_retry_is_bounded_and_specific(client, monkeypatch, message, attempts):
    http, fake = client
    insert = Mock(side_effect=DatabaseError(message))
    monkeypatch.setattr(fake, "insert", insert)
    with pytest.raises(DatabaseError):
        http.post("/activity-intervals/batch", json={"events": [event()]})
    assert insert.call_count == attempts
