import json

from fastapi.testclient import TestClient

from app import activity, auth
from app.main import app, http_exception_handler
from starlette.exceptions import HTTPException


def test_health_and_unauthorized_routes_match(monkeypatch, tmp_path):
    from app import main

    monkeypatch.setattr(main, "MAINTENANCE_FILE", tmp_path / "absent")
    client = TestClient(app)
    for path in ("/health", "/auth/sessions", "/activity-intervals"):
        params = {"from": "2026-01-01T00:00:00Z", "to": "2026-01-02T00:00:00Z"} if path == "/activity-intervals" else {}
        current = client.get("/api" + path, params=params, follow_redirects=False)
        legacy = client.get("/api/v1" + path, params=params, follow_redirects=False)
        assert current.status_code == legacy.status_code
        assert current.json() == legacy.json()
        assert current.status_code == (200 if path == "/health" else 401)


def test_error_message_limits_count_unicode_code_points():
    code = "machine_" + "x" * 1100
    for length in (1023, 1024, 1025):
        message = "😀" * length
        auth_response = auth.auth_error_handler(None, auth.AuthError(400, code, message))
        auth_body = json.loads(auth_response.body)
        assert auth_body["message"] == message[:1024]
        assert auth_body["code"] == code
        error = activity._event_error(0, code, message)
        response = activity._json_error(400, code, message, [error])
        body = json.loads(response.body)
        assert body["message"] == message[:1024]
        assert body["event_errors"][0] == {"index": 0, "code": code, "message": message[:1024]}


def test_http_exception_preserves_machine_code_and_limits_message():
    import asyncio

    code = "custom_" + "x" * 1100
    response = asyncio.run(http_exception_handler(None, HTTPException(
        400, detail={"code": code, "message": "😀" * 1025,
                     "event_errors": [{"index": 0, "code": code, "message": "😀" * 1025}]})))
    body = json.loads(response.body)
    assert body["code"] == body["event_errors"][0]["code"] == code
    assert len(body["message"]) == len(body["event_errors"][0]["message"]) == 1024


def test_login_replaces_legacy_cookie_and_logout_clears_both_paths(tmp_path, monkeypatch):
    from collections import defaultdict, deque
    from types import SimpleNamespace
    from app.auth_models import AuthStore
    from app.config import Settings

    store = AuthStore(str(tmp_path / "auth.sqlite"))
    store.initialize("isolated test password")
    monkeypatch.setattr(auth, "_store", store)
    monkeypatch.setattr(auth, "_settings", SimpleNamespace(cookie_secure=False, cookie_path="/api"))
    monkeypatch.setattr(auth, "_attempts", defaultdict(deque))
    monkeypatch.setattr("app.main.MAINTENANCE_FILE", tmp_path / "absent")
    assert Settings(cookie_path="/api/v1", initial_password=None).cookie_path == "/api"

    client = TestClient(app)
    client.cookies.set("gaze_session", "expired-legacy-token", domain="testserver.local", path="/api/v1")
    # Login does not require the old session to be valid.
    login = client.post("/api/auth/sessions",
                        json={"password": "isolated test password", "client_type": "web"})
    assert login.status_code == 201
    assert [(cookie.path, cookie.value) for cookie in client.cookies.jar if cookie.name == "gaze_session"][0][0] == "/api"
    assert client.get("/api/v1/auth/sessions").status_code == 200
    assert client.get("/api/auth/sessions").status_code == 200
    assert client.delete("/api/v1/auth/sessions/current").status_code == 204
    assert client.get("/api/auth/sessions").status_code == 401
    assert not [cookie for cookie in client.cookies.jar if cookie.name == "gaze_session"]
