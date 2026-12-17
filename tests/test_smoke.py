"""Smoke tests for the project scaffold."""

from fastapi.testclient import TestClient

from app.main import app


def test_tools_endpoint_exists() -> None:
    client = TestClient(app)
    resp = client.get("/tools")
    assert resp.status_code == 200
    assert "tools" in resp.json()
