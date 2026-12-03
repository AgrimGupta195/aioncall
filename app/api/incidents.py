"""Alert ingestion and incident query endpoints."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.core.auth import get_current_user
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import Incident, Service
from app.db.session import get_db

logger = get_logger(__name__)
router = APIRouter(tags=["incidents"])


class AlertPayload(BaseModel):
    """Incoming alert payload from a monitored service or webhook."""

    service_name: str = Field(min_length=1, max_length=128)
    repo_url: str = Field(default="https://github.com/example/demo-service", max_length=512)
    title: str = Field(min_length=1, max_length=256)
    severity: str = Field(default="high", max_length=32)
    details: dict[str, Any] = Field(default_factory=dict)


class AlertAcceptedResponse(BaseModel):
    """Response returned when an alert is accepted and queued."""

    incident_id: str
    service_id: str
    status: str


class AgentStepPublic(BaseModel):
    """Serialized agent step for incident detail responses."""

    id: str
    step_number: int
    tool: str
    input: dict[str, Any]
    output: dict[str, Any] | str
    tokens: int
    cost: float
    created_at: datetime


class IncidentSummary(BaseModel):
    """Summary item for GET /incidents."""

    id: str
    service_id: str
    service_name: str
    status: str
    alert: dict[str, Any]
    root_cause: str | None = None
    created_at: datetime


class IncidentDetail(IncidentSummary):
    """Full incident report, evidence, steps, and cost."""

    evidence: list[Any] | dict[str, Any] | None = None
    confidence: float | None = None
    proposed_action: dict[str, Any] | None = None
    steps: list[AgentStepPublic] = Field(default_factory=list)
    total_tokens: int = 0
    total_cost: float = 0.0


@router.post(
    "/alerts",
    response_model=AlertAcceptedResponse,
    status_code=status.HTTP_201_CREATED,
)
def receive_alert(
    payload: AlertPayload,
    db: Session = Depends(get_db),
    x_alert_secret: str | None = Header(default=None),
) -> AlertAcceptedResponse:
    """Receive a service alert, persist the incident, and queue investigation."""
    settings = get_settings()
    if x_alert_secret is not None and x_alert_secret != settings.alert_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid alert webhook secret",
        )

    service = db.scalar(select(Service).where(Service.name == payload.service_name))
    if not service:
        service = Service(name=payload.service_name, repo_url=payload.repo_url)
        db.add(service)
        db.flush()

    incident = Incident(
        service_id=service.id,
        alert={
            "title": payload.title,
            "severity": payload.severity,
            "details": payload.details,
        },
        status="queued",
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)

    logger.info("Alert accepted for service=%s incident=%s", service.name, incident.id)
    return AlertAcceptedResponse(
        incident_id=incident.id,
        service_id=service.id,
        status=incident.status,
    )


@router.get("/incidents", response_model=list[IncidentSummary])
def list_incidents(
    db: Session = Depends(get_db),
    _: dict = Depends(get_current_user),
) -> list[IncidentSummary]:
    """List all recorded incidents, newest first."""
    rows = db.scalars(
        select(Incident)
        .options(selectinload(Incident.service))
        .order_by(desc(Incident.created_at))
    ).all()

    return [
        IncidentSummary(
            id=inc.id,
            service_id=inc.service_id,
            service_name=inc.service.name,
            status=inc.status,
            alert=inc.alert,
            root_cause=inc.root_cause,
            created_at=inc.created_at,
        )
        for inc in rows
    ]


@router.get("/incidents/{incident_id}", response_model=IncidentDetail)
def get_incident(
    incident_id: str,
    db: Session = Depends(get_db),
    _: dict = Depends(get_current_user),
) -> IncidentDetail:
    """Return full report, evidence, agent steps, and cost for one incident."""
    incident = db.scalar(
        select(Incident)
        .options(selectinload(Incident.service), selectinload(Incident.steps))
        .where(Incident.id == incident_id)
    )
    if not incident:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found",
        )

    ordered_steps = sorted(incident.steps, key=lambda s: s.step_number)
    total_tokens = sum(s.tokens for s in ordered_steps)
    total_cost = round(sum(s.cost for s in ordered_steps), 6)

    return IncidentDetail(
        id=incident.id,
        service_id=incident.service_id,
        service_name=incident.service.name,
        status=incident.status,
        alert=incident.alert,
        root_cause=incident.root_cause,
        evidence=incident.evidence,
        confidence=incident.confidence,
        proposed_action=incident.proposed_action,
        created_at=incident.created_at,
        steps=[
            AgentStepPublic(
                id=s.id,
                step_number=s.step_number,
                tool=s.tool,
                input=s.input,
                output=s.output,
                tokens=s.tokens,
                cost=s.cost,
                created_at=s.created_at,
            )
            for s in ordered_steps
        ],
        total_tokens=total_tokens,
        total_cost=total_cost,
    )
