"""LangGraph state and structured diagnosis output schemas."""

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field


class ProposedAction(BaseModel):
    """Action proposed by the agent (always gated by human approval)."""

    action_type: Literal["open_pull_request", "rollback", "none"] = "none"
    summary: str = ""
    target_file: str | None = None
    patch_diff: str | None = None


class DiagnosisReport(BaseModel):
    """Structured final output required from the investigation agent."""

    cause: str = Field(description="Root cause or 'cause unknown' if evidence is weak.")
    evidence: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    proposed_action: ProposedAction = Field(default_factory=ProposedAction)


class AgentState(TypedDict):
    """Mutable state passed between LangGraph nodes."""

    incident_id: str
    service_name: str
    repo_url: str
    alert: dict[str, Any]
    step_count: int
    max_steps: int
    total_tokens: int
    total_cost: float
    max_cost: float
    observations: list[dict[str, Any]]
    next_tool: dict[str, Any] | None
    done: bool
    report: dict[str, Any] | None
