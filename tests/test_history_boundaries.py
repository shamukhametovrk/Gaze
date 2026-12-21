from datetime import datetime, timezone
from uuid import UUID, uuid4

from clickhouse_connect.driver.binding import bind_query
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import activity
from app import auth
from app.auth import get_current_session


class HistoryStore:
    def __init__(self):
        self.queries = []
        self.rows = []

    def query(self, sql, parameters):
        self.queries.append((sql, parameters))
        return type("Result", (), {"result_rows": self.rows})()


def history_client():
    app = FastAPI()
    app.include_router(activity.router)
    app.dependency_overrides[get_current_session] = lambda: {"collector_id": uuid4(), "client_type": "web"}
    store = HistoryStore()
    app.state.activity_client = store
    return TestClient(app), store


def test_equivalent_offsets_keep_cursor_and_filter_bounds():
    client, store = history_client()
    instant = datetime(2026, 3, 29, 0, 30, tzinfo=timezone.utc)
    collector = uuid4()
    def row(id):
        return (UUID(int=id), collector, "android", "application", "test",
                "android_app_foreground", instant, instant.replace(second=10),
                "periodic_flush", instant)

    store.rows = [row(1), row(2)]
    filters = {"from": "2026-03-29T01:00:00+01:00", "to": "2026-03-29T04:00:00+02:00",
               "collector_id": str(collector), "source": "android", "target_type": "application",
               "target_id": "test", "end_reason": "periodic_flush", "limit": 1}
    response = client.get("/activity-intervals", params=filters)
    assert response.status_code == 200
    cursor = response.json()["next_cursor"]
    assert cursor
    store.rows = [row(2)]
    response = client.get("/activity-intervals", params={
        **filters, "from": "2026-03-29T00:00:00Z", "to": "2026-03-29T02:00:00Z", "cursor": cursor})
    assert response.status_code == 200
    assert response.json()["items"][0]["interval_id"] == str(UUID(int=2))
    sql, params = store.queries[-1]
    _, bound = bind_query(sql, params)
    assert bound["param_from"] == "2026-03-29 00:00:00.000000"
    assert bound["param_to"] == "2026-03-29 02:00:00.000000"
    assert all(params[k] == filters[k] for k in ("collector_id", "source", "target_type", "target_id", "end_reason"))
    assert "ended_at >" in sql and "started_at <" in sql
    assert client.get("/activity-intervals", params={**filters, "target_id": "other", "cursor": cursor}).status_code == 400


def test_invalid_period_never_queries_store():
    client, store = history_client()
    for start, end in [
        ("2026-01-01T00:00:00", "2026-01-02T00:00:00Z"),
        ("2026-01-01T00:00:00Z", "2026-01-01T03:00:00+03:00"),
        ("2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z"),
    ]:
        assert client.get("/activity-intervals", params={"from": start, "to": end}).status_code == 422
    assert store.queries == []


def test_period_collectors_come_from_history_with_current_names(monkeypatch):
    app = FastAPI()
    app.include_router(auth.router)
    app.dependency_overrides[get_current_session] = lambda: {"client_type": "web"}
    store = HistoryStore()
    app.state.activity_client = store
    first, last = uuid4(), uuid4()
    store.rows = [(first, "windows_agent"), (last, "windows_agent")]
    monkeypatch.setattr(auth, "collector_names", lambda ids: {str(first): "Windows 1", str(last): "Renamed"})
    client = TestClient(app)
    period = {"from": "2026-01-01T03:00:00+03:00", "to": "2026-01-02T03:00:00+03:00"}
    response = client.get("/auth/collectors", params=period)
    assert response.status_code == 200
    assert {item["collector_id"]: item["name"] for item in response.json()["items"]} == {
        str(first): "Windows 1", str(last): "Renamed"}
    sql, params = store.queries[-1]
    assert "DISTINCT collector_id" in sql and "ended_at >" in sql and "started_at <" in sql
    _, bound = bind_query(sql, params)
    assert bound["param_from"] == "2026-01-01 00:00:00.000000"
    assert client.get("/auth/collectors", params={"from": period["from"]}).status_code == 422


def test_newest_first_cursor_is_direction_bound():
    client, store = history_client()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.rows = [(UUID(int=i), uuid4(), "android", "application", "test",
                   "android_app_foreground", start, start.replace(second=1),
                   "periodic_flush", start) for i in [2, 1]]
    query = {"from": start.isoformat(), "to": start.replace(day=2).isoformat(),
             "order": "desc", "limit": 1}
    url = "/activity-intervals"
    cursor = client.get(url, params=query).json()["next_cursor"]
    assert cursor
    query["cursor"] = cursor
    assert client.get(url, params=query).status_code == 200
    sql = store.queries[-1][0]
    assert "(started_at, interval_id) <" in sql
    assert "ORDER BY started_at DESC, interval_id DESC" in sql
    assert client.get(url, params={**query, "order": "asc"}).status_code == 400
