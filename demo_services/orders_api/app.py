"""Demo microservice (orders-api) with on-demand injected bugs and observability."""

import json
import logging
import os
import sys
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest


class JsonFormatter(logging.Formatter):
    """Emit structured JSON logs for Grafana Alloy / Loki."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "service": "orders-api",
            "logger": record.name,
            "message": record.getMessage(),
        }
        if hasattr(record, "extra_data"):
            payload["extra"] = record.extra_data
        return json.dumps(payload)


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
logger = logging.getLogger("orders-api")
logger.setLevel(logging.INFO)
logger.handlers = [handler]
logger.propagate = False

REQUEST_COUNT = Counter(
    "orders_api_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status"],
)
REQUEST_LATENCY = Histogram(
    "orders_api_request_duration_seconds",
    "HTTP request latency in seconds",
    ["endpoint"],
)
MEMORY_LEAK_BYTES = Gauge(
    "orders_api_leak_cache_bytes",
    "Simulated leaked memory cache size in bytes",
)

# Runtime fault-injection state (controlled via /faults/* endpoints)
FAULT_STATE: dict[str, Any] = {
    "bad_config": False,
    "slow_query": False,
    "memory_leak": False,
    "leak_cache": [],
    "config": {"TAX_RATE": 0.08},
}

app = FastAPI(title="orders-api (Demo Service)", version="0.1.0")


@app.middleware("http")
async def metrics_middleware(request: Request, call_next: Any) -> Response:
    start = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        elapsed = time.perf_counter() - start
        endpoint = request.url.path
        REQUEST_COUNT.labels(request.method, endpoint, str(status_code)).inc()
        REQUEST_LATENCY.labels(endpoint).observe(elapsed)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "orders-api"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/checkout")
def checkout(amount: float = 100.0) -> dict[str, float]:
    """Bug 1 (bad_config): Missing TAX_RATE config causes KeyError 500."""
    try:
        tax_rate = FAULT_STATE["config"]["TAX_RATE"]
    except KeyError as exc:
        logger.error(
            "KeyError: 'TAX_RATE' missing in runtime config during /checkout",
            extra={"extra_data": {"endpoint": "/checkout", "bug": "bad_config"}},
        )
        raise HTTPException(status_code=500, detail="Missing TAX_RATE configuration") from exc

    total = round(amount * (1 + tax_rate), 2)
    return {"amount": amount, "tax_rate": tax_rate, "total": total}


@app.get("/orders")
def list_orders() -> dict[str, Any]:
    """Bug 2 (slow_query): Unindexed N+1 query simulation causing high latency."""
    if FAULT_STATE["slow_query"]:
        delay = float(os.getenv("SLOW_QUERY_DELAY_SEC", "1.5"))
        logger.warning(
            "Slow DB query detected on table orders: full table scan took %.2fs",
            delay,
            extra={"extra_data": {"endpoint": "/orders", "bug": "slow_query", "duration_sec": delay}},
        )
        time.sleep(delay)
    return {"orders": [{"id": "ord-101", "total": 108.0}]}


@app.get("/reports")
def generate_report() -> dict[str, int]:
    """Bug 3 (memory_leak): Unbounded in-memory cache allocation."""
    if FAULT_STATE["memory_leak"]:
        chunk = "x" * 1024 * 256  # 256 KB per call
        FAULT_STATE["leak_cache"].append(chunk)
        leaked_bytes = sum(len(item) for item in FAULT_STATE["leak_cache"])
        MEMORY_LEAK_BYTES.set(leaked_bytes)
        logger.warning(
            "Memory cache growing without eviction: %d bytes allocated",
            leaked_bytes,
            extra={"extra_data": {"endpoint": "/reports", "bug": "memory_leak", "bytes": leaked_bytes}},
        )
        return {"cache_entries": len(FAULT_STATE["leak_cache"]), "leaked_bytes": leaked_bytes}

    return {"cache_entries": 0, "leaked_bytes": 0}


@app.post("/faults/trigger/{bug_name}")
def trigger_fault(bug_name: str) -> dict[str, Any]:
    """Enable an injected bug on demand."""
    if bug_name == "bad_config":
        FAULT_STATE["bad_config"] = True
        FAULT_STATE["config"].pop("TAX_RATE", None)
    elif bug_name == "slow_query":
        FAULT_STATE["slow_query"] = True
    elif bug_name == "memory_leak":
        FAULT_STATE["memory_leak"] = True
    else:
        raise HTTPException(status_code=404, detail=f"Unknown bug: {bug_name}")

    logger.error("Injected fault enabled: %s", bug_name)
    return {"triggered": bug_name, "active": True}


@app.post("/faults/reset")
def reset_faults() -> dict[str, str]:
    """Reset all injected bugs to healthy defaults."""
    FAULT_STATE["bad_config"] = False
    FAULT_STATE["slow_query"] = False
    FAULT_STATE["memory_leak"] = False
    FAULT_STATE["leak_cache"].clear()
    FAULT_STATE["config"] = {"TAX_RATE": 0.08}
    MEMORY_LEAK_BYTES.set(0)
    logger.info("All injected faults reset to healthy state")
    return {"status": "reset"}
