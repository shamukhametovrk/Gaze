import json

from fastapi.testclient import TestClient

from app import backup_status
from app.main import app


def test_backup_status_requires_authentication_and_excludes_paths(tmp_path, monkeypatch):
    status = tmp_path / "status.json"
    monkeypatch.setattr(backup_status, "STATUS_FILE", status)
    client = TestClient(app)
    assert client.get("/api/backup/status").status_code == 401
    app.dependency_overrides[backup_status.get_current_session] = lambda: {}
    try:
        assert client.get("/api/backup/status").json() == {"last_success": None, "last_attempt": None}
        status.write_text(json.dumps({"last_success": "yesterday", "last_attempt": {
            "time": "today", "kind": "automatic", "result": "failed",
            "error": "disk full", "path": "/private/backup"}}), encoding="utf-8")
        result = client.get("/api/backup/status").json()
        assert result["last_success"] == "yesterday"
        assert result["last_attempt"]["error"] == "disk full"
        assert "path" not in result["last_attempt"]
    finally:
        app.dependency_overrides.pop(backup_status.get_current_session)
