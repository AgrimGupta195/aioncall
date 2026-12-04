"""Read-only tool for recalling similar past incidents from incident_memory."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import IncidentMemory
from app.db.session import SessionLocal


def recall_incidents(
    query_text: str,
    limit: int = 3,
    db: Session | None = None,
) -> dict[str, Any]:
    """Search incident_memory for past incidents relevant to query_text."""
    safe_limit = max(1, min(limit, 10))
    owns_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        memories = session.scalars(select(IncidentMemory)).all()
        terms = [t.lower() for t in query_text.split() if len(t) > 2]

        scored: list[tuple[int, IncidentMemory]] = []
        for mem in memories:
            summary_lower = mem.summary.lower()
            score = sum(1 for term in terms if term in summary_lower)
            if score > 0 or not terms:
                scored.append((score, mem))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        matches = [
            {
                "incident_id": mem.incident_id,
                "summary": mem.summary,
                "match_score": score,
            }
            for score, mem in scored[:safe_limit]
        ]
        return {"query": query_text, "count": len(matches), "matches": matches}
    finally:
        if owns_session:
            session.close()
