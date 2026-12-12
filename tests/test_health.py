from fastapi.testclient import TestClient

from app.main import app


def test_health_is_public_and_reports_api_version():
    response = TestClient(app).get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "api_version": 1}


def test_health_openapi_declares_integer_api_version_one():
    operation = app.openapi()["paths"]["/api/v1/health"]["get"]
    response_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    health_schema = app.openapi()["components"]["schemas"][response_schema["$ref"].split("/")[-1]]

    api_version = health_schema["properties"]["api_version"]
    assert "api_version" in health_schema["required"]
    assert api_version["type"] == "integer"
    assert api_version["const"] == 1
