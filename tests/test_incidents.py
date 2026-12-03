"""Tests for alert ingestion and incident query endpoints."""

from fastapi.testclient import TestClient


def _auth_header(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/auth/signup",
        json={"email": "oncall@example.com", "password": "strongpassword123"},
    )
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_receive_alert_and_list_incidents(client: TestClient) -> None:
    alert_resp = client.post(
        "/alerts",
        json={
            "service_name": "orders-api",
            "repo_url": "https://github.com/example/orders-api",
            "title": "High 5xx error rate",
            "severity": "critical",
            "details": {"error_rate": 0.42},
        },
    )
    assert alert_resp.status_code == 201
    alert_data = alert_resp.json()
    assert alert_data["status"] == "queued"
    incident_id = alert_data["incident_id"]

    # Unauthenticated access to /incidents must be rejected.
    assert client.get("/incidents").status_code == 401

    headers = _auth_header(client)
    list_resp = client.get("/incidents", headers=headers)
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert len(items) == 1
    assert items[0]["id"] == incident_id
    assert items[0]["service_name"] == "orders-api"

    detail_resp = client.get(f"/incidents/{incident_id}", headers=headers)
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == incident_id
    assert detail["total_tokens"] == 0
    assert detail["total_cost"] == 0.0


def test_alert_rejects_invalid_webhook_secret(client: TestClient) -> None:
    resp = client.post(
        "/alerts",
        headers={"X-Alert-Secret": "wrong-secret"},
        json={"service_name": "orders-api", "title": "Spike"},
    )
    assert resp.status_code == 401


def test_get_missing_incident_returns_404(client: TestClient) -> None:
    headers = _auth_header(client)
    resp = client.get("/incidents/non-existent-id", headers=headers)
    assert resp.status_code == 404
