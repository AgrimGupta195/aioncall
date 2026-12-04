"""Tests for the orders-api demo service and its 3 injected bugs."""

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

_DEMO_APP_PATH = Path(__file__).resolve().parent.parent / "demo_services" / "orders_api" / "app.py"
_SPEC = importlib.util.spec_from_file_location("demo_orders_api", _DEMO_APP_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)

demo_client = TestClient(_MODULE.app)


@pytest.fixture(autouse=True)
def _reset_demo_faults() -> None:
    demo_client.post("/faults/reset")


def test_demo_health_and_metrics() -> None:
    health = demo_client.get("/health")
    assert health.status_code == 200
    assert health.json()["service"] == "orders-api"

    metrics = demo_client.get("/metrics")
    assert metrics.status_code == 200
    assert "orders_api_requests_total" in metrics.text


def test_bad_config_bug_trigger_and_reset() -> None:
    ok_resp = demo_client.post("/checkout?amount=100")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["total"] == 108.0

    trig = demo_client.post("/faults/trigger/bad_config")
    assert trig.status_code == 200

    broken_resp = demo_client.post("/checkout?amount=100")
    assert broken_resp.status_code == 500

    demo_client.post("/faults/reset")
    recovered = demo_client.post("/checkout?amount=100")
    assert recovered.status_code == 200


def test_slow_query_bug_trigger(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLOW_QUERY_DELAY_SEC", "0.05")
    trig = demo_client.post("/faults/trigger/slow_query")
    assert trig.status_code == 200

    resp = demo_client.get("/orders")
    assert resp.status_code == 200
    assert len(resp.json()["orders"]) == 1


def test_memory_leak_bug_trigger() -> None:
    trig = demo_client.post("/faults/trigger/memory_leak")
    assert trig.status_code == 200

    r1 = demo_client.get("/reports")
    r2 = demo_client.get("/reports")
    assert r1.status_code == 200
    assert r2.json()["leaked_bytes"] > r1.json()["leaked_bytes"]
