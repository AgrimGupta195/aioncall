"""Read-only tool for querying Prometheus service metrics."""

from typing import Any

import httpx

from app.core.config import get_settings

METRIC_TEMPLATES: dict[str, str] = {
    "error_rate": 'sum(rate(orders_api_requests_total{{service="{service}",status=~"5.."}}[5m]))',
    "request_rate": 'sum(rate(orders_api_requests_total{{service="{service}"}}[5m]))',
    "p95_latency": (
        'histogram_quantile(0.95, sum(rate(orders_api_request_duration_seconds_bucket'
        '{{service="{service}"}}[5m])) by (le))'
    ),
    "memory_bytes": 'orders_api_leak_cache_bytes{{service="{service}"}}',
}


def query_metrics(
    service_name: str,
    metric_preset: str = "error_rate",
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Run an allowlisted PromQL template against Prometheus."""
    template = METRIC_TEMPLATES.get(metric_preset)
    if template is None:
        return {
            "service": service_name,
            "error": f"Unknown metric_preset '{metric_preset}'. Allowed: {list(METRIC_TEMPLATES)}",
            "results": [],
        }

    promql = template.format(service=service_name)
    settings = get_settings()
    url = f"{settings.prometheus_url.rstrip('/')}/api/v1/query"

    try:
        if http_client is not None:
            resp = http_client.get(url, params={"query": promql}, timeout=10.0)
        else:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(url, params={"query": promql})
        resp.raise_for_status()
        payload = resp.json()
    except httpx.HTTPError as exc:
        return {"service": service_name, "error": f"Prometheus query failed: {exc}", "results": []}

    results = payload.get("data", {}).get("result", [])
    return {
        "service": service_name,
        "metric_preset": metric_preset,
        "promql": promql,
        "results": results,
    }
