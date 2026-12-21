from fastapi.testclient import TestClient

from app.main import app


def test_health_is_public_and_reports_api_version():
    response = TestClient(app).get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "api_version": 1, "interval_revisions": True}


def test_health_openapi_declares_integer_api_version_one():
    operation = app.openapi()["paths"]["/api/health"]["get"]
    response_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    health_schema = app.openapi()["components"]["schemas"][response_schema["$ref"].split("/")[-1]]

    api_version = health_schema["properties"]["api_version"]
    assert "api_version" in health_schema["required"]
    assert api_version["type"] == "integer"
    assert api_version["const"] == 1


def test_maintenance_rejects_writes_and_session_renewal_but_allows_health(tmp_path, monkeypatch):
    from app import main

    marker = tmp_path / ".maintenance"
    monkeypatch.setattr(main, "MAINTENANCE_FILE", marker)
    client = TestClient(app)
    marker.touch()
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/auth/sessions").status_code == 503
    assert client.post("/api/v1/activity-intervals/batch", json={}).status_code == 503
    marker.unlink()
    assert client.get("/api/v1/auth/sessions").status_code == 401
