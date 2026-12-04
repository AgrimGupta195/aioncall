"""Tests for Day 6 Celery queuing, background task execution, and SSE streaming."""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.api import incidents as incidents_api
from app.db.models import AgentStep, Incident, Service
from app.workers.tasks import execute_incident_investigation


def _auth_header(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/auth/signup",
        json={"email": "stream@example.com", "password": "strongpassword123"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_post_alert_enqueues_celery_task(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued_ids: list[str] = []
    monkeypatch.setattr(
        incidents_api.investigate_incident_task,
        "delay",
        lambda incident_id: queued_ids.append(incident_id),
    )

    resp = client.post(
        "/alerts",
        json={"service_name": "orders-api", "title": "500 errors on /checkout"},
    )
    assert resp.status_code == 201
    incident_id = resp.json()["incident_id"]
    assert queued_ids == [incident_id]


def test_execute_incident_investigation_updates_status(db_session: Session) -> None:
    svc = Service(name="orders-api", repo_url="https://github.com/example/orders-api")
    db_session.add(svc)
    db_session.flush()

    inc = Incident(service_id=svc.id, alert={"title": "Checkout 500"}, status="queued")
    db_session.add(inc)
    db_session.commit()

    result = execute_incident_investigation(inc.id, db=db_session)
    assert result["incident_id"] == inc.id

    db_session.refresh(inc)
    assert inc.status in {"completed", "awaiting_approval"}
    assert inc.root_cause is not None


def test_stream_incident_steps_sse(client: TestClient, db_session: Session) -> None:
    svc = Service(name="orders-api", repo_url="https://github.com/example/orders-api")
    db_session.add(svc)
    db_session.flush()

    inc = Incident(
        service_id=svc.id,
        alert={"title": "Checkout 500"},
        status="awaiting_approval",
        root_cause="Missing TAX_RATE",
        confidence=0.92,
    )
    db_session.add(inc)
    db_session.flush()

    db_session.add(
        AgentStep(
            incident_id=inc.id,
            step_number=1,
            tool="search_logs",
            input={"service_name": "orders-api"},
            output={"logs": "KeyError TAX_RATE"},
            tokens=120,
            cost=0.000012,
        )
    )
    db_session.commit()

    # Requires JWT authentication
    assert client.get(f"/incidents/{inc.id}/stream").status_code == 401

    headers = _auth_header(client)
    with client.stream("GET", f"/incidents/{inc.id}/stream", headers=headers) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        body = "".join(resp.iter_text())

    assert "event: step" in body
    assert '"tool": "search_logs"' in body
    assert "event: complete" in body
    assert '"root_cause": "Missing TAX_RATE"' in body


def test_stream_missing_incident_returns_404(client: TestClient) -> None:
    headers = _auth_header(client)
    resp = client.get("/incidents/does-not-exist/stream", headers=headers)
    assert resp.status_code == 404
