"""Read-only tool for searching service logs in Grafana Loki."""

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.core.config import get_settings
from app.tools.sanitizer import wrap_untrusted_data


def search_logs(
    service_name: str,
    query: str = "",
    minutes: int = 15,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Query Loki for recent logs matching a service and optional filter text."""
    settings = get_settings()
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=max(1, min(minutes, 120)))

    logql = f'{{container=~".*{service_name}.*"}}'
    if query:
        safe_filter = query.replace('"', "")
        logql = f'{logql} |= "{safe_filter}"'

    params = {
        "query": logql,
        "start": str(int(start.timestamp() * 1_000_000_000)),
        "end": str(int(end.timestamp() * 1_000_000_000)),
        "limit": 50,
    }

    url = f"{settings.loki_url.rstrip('/')}/loki/api/v1/query_range"
    try:
        if http_client is not None:
            resp = http_client.get(url, params=params, timeout=10.0)
        else:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()
    except httpx.HTTPError as exc:
        return {"service": service_name, "error": f"Loki query failed: {exc}", "entries": []}

    lines: list[str] = []
    for stream in data.get("data", {}).get("result", []):
        for ts, line in stream.get("values", []):
            lines.append(f"[{ts}] {line}")

    wrapped = wrap_untrusted_data("loki_logs", "\n".join(lines) if lines else "No logs found.")
    return {
        "service": service_name,
        "query": logql,
        "count": len(lines),
        "logs": wrapped,
    }
