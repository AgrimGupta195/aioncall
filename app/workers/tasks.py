"""Background Celery tasks for incident investigation."""

from sqlalchemy.orm import Session

from app.agent.graph import run_investigation
from app.core.logging import get_logger
from app.db.models import Incident
from app.db.session import SessionLocal
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


def execute_incident_investigation(incident_id: str, db: Session | None = None) -> dict[str, str]:
    """Run or resume an incident investigation using the provided or a fresh DB session."""
    owns_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        report = run_investigation(incident_id=incident_id, db=session)
        logger.info(
            "Investigation finished for incident=%s cause=%s",
            incident_id,
            report.cause,
        )
        return {"incident_id": incident_id, "cause": report.cause}
    except Exception:
        incident = session.get(Incident, incident_id)
        if incident is not None and incident.status == "investigating":
            incident.status = "failed"
            session.commit()
        raise
    finally:
        if owns_session:
            session.close()


@celery_app.task(
    name="app.workers.tasks.investigate_incident_task",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def investigate_incident_task(incident_id: str) -> dict[str, str]:
    """Celery task wrapper that executes an incident investigation."""
    logger.info("Celery worker picked up incident=%s", incident_id)
    return execute_incident_investigation(incident_id=incident_id)
