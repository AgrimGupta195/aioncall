"""Read-only tool for running strictly allowlisted diagnostic DB queries."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Incident, Service
from app.db.session import SessionLocal

ALLOWLISTED_QUERIES = ("incident_counts_by_status", "recent_incidents", "registered_services")


def inspect_database(query_name: str, db: Session | None = None) -> dict[str, Any]:
    """Execute one of the allowlisted read-only diagnostic queries."""
    if query_name not in ALLOWLISTED_QUERIES:
        return {
            "error": f"Query '{query_name}' is not allowlisted. Allowed: {list(ALLOWLISTED_QUERIES)}",
            "rows": [],
        }

    owns_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        if query_name == "incident_counts_by_status":
            rows = session.execute(
                select(Incident.status, func.count(Incident.id)).group_by(Incident.status)
            ).all()
            return {
                "query_name": query_name,
                "rows": [{"status": status, "count": count} for status, count in rows],
            }

        if query_name == "recent_incidents":
            rows = session.scalars(
                select(Incident).order_by(Incident.created_at.desc()).limit(5)
            ).all()
            return {
                "query_name": query_name,
                "rows": [
                    {
                        "id": inc.id,
                        "status": inc.status,
                        "root_cause": inc.root_cause,
                    }
                    for inc in rows
                ],
            }

        services = session.scalars(select(Service).order_by(Service.name)).all()
        return {
            "query_name": query_name,
            "rows": [{"id": s.id, "name": s.name, "repo_url": s.repo_url} for s in services],
        }
    finally:
        if owns_session:
            session.close()
