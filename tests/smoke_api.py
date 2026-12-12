"""Exercise the deployed API and ClickHouse through HTTP."""

import json
import os
import urllib.request
import uuid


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


assert call("GET", "/health") == (200, {"status": "ok", "api_version": 1})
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
assert call("DELETE", "/auth/sessions/current", token=token)[0] == 204
print("API smoke test passed")
