"""Exercise the deployed API and ClickHouse through HTTP."""

import json
import os
import urllib.request
import uuid
from urllib.parse import urlencode


BASE = os.environ.get("GAZE_API_URL", "http://127.0.0.1:8000/api/v1")
PASSWORD = os.environ["INITIAL_PASSWORD"]

with urllib.request.urlopen(BASE.removesuffix("/api/v1") + "/", timeout=10) as web_response:
    assert web_response.status == 200
    assert b"Gaze" in web_response.read()


def call(method, path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=10) as response:
        content = response.read()
        return response.status, json.loads(content) if content else None


status, health = call("GET", "/health")
assert status == 200 and health["status"] == "ok" and health["api_version"] == 1
assert health["interval_revisions"] is True
collector_id = str(uuid.uuid4())
status, login = call("POST", "/auth/sessions", {
    "password": PASSWORD, "client_type": "android", "collector_id": collector_id,
})
assert status == 201
token = login["session_token"]
event = {
    "interval_id": str(uuid.uuid4()), "collector_id": collector_id,
    "source": "android", "target_type": "application", "target_id": "com.example.smoke",
    "measurement_basis": "android_app_foreground",
    "started_at": "2026-01-01T10:00:00+03:00",
    "ended_at": "2026-01-01T10:00:10+03:00", "end_reason": "periodic_flush",
}
for _ in range(2):
    assert call("POST", "/activity-intervals/batch", {"events": [event]}, token)[0] == 204
status, page = call(
    "GET", "/activity-intervals?from=2026-01-01T00%3A00%3A00Z&to=2026-01-02T00%3A00%3A00Z",
    token=token,
)
assert status == 200
assert [item["interval_id"] for item in page["items"]].count(event["interval_id"]) == 1

# Exercise DateTime64 boundaries and keyset pagination within the same second.
precise_events = [
    {**event, "interval_id": str(uuid.uuid4()),
     "started_at": f"2026-01-01T07:00:20.{start}Z",
     "ended_at": f"2026-01-01T07:00:20.{end}Z"}
    for start, end in [
        ("010000", "100001"),  # ends exactly at the lower bound
        ("123456", "650000"),
        ("223456", "660000"),
        ("700002", "800000"),  # starts exactly at the upper bound
    ]
]
assert call("POST", "/activity-intervals/batch", {"events": precise_events}, token)[0] == 204
filters = {"from": "2026-01-01T07:00:20.100001Z", "to": "2026-01-01T07:00:20.700002Z",
           "collector_id": collector_id, "limit": 1}
status, first = call("GET", "/activity-intervals?" + urlencode(filters), token=token)
assert status == 200 and first["next_cursor"]
assert [item["interval_id"] for item in first["items"]] == [precise_events[1]["interval_id"]]
status, second = call("GET", "/activity-intervals?" + urlencode(
    {**filters, "cursor": first["next_cursor"]}), token=token)
assert status == 200 and second["next_cursor"] is None
assert [item["interval_id"] for item in second["items"]] == [precise_events[2]["interval_id"]]
# The projection scan must retain a 60-second interval overlapping the
# lower bound by a single microsecond, even across a midnight boundary.
edge = {**event, "interval_id": str(uuid.uuid4()),
        "started_at": "2026-01-02T23:59:00.000001Z",
        "ended_at": "2026-01-03T00:00:00.000001Z"}
assert call("POST", "/activity-intervals/batch", {"events": [edge, edge]}, token)[0] == 204
edge_filter = {"from": "2026-01-03T00:00:00Z", "to": "2026-01-03T00:00:01Z",
               "collector_id": collector_id, "limit": 1}
status, page = call("GET", "/activity-intervals?" + urlencode(edge_filter), token=token)
assert status == 200 and page["next_cursor"] is None
assert [item["interval_id"] for item in page["items"]] == [edge["interval_id"]]
assert call("DELETE", "/auth/sessions/current", token=token)[0] == 204
print("API smoke test passed")
