"""LangGraph incident-investigation workflow with step persistence and crash-resume."""

from collections.abc import Callable
from typing import Any

from langgraph.graph import END, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.models import AgentModelClient, FakeModelClient, OpenAICompatibleClient
from app.agent.state import AgentState, DiagnosisReport
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import AgentStep, Incident
from app.tools.database import inspect_database
from app.tools.git import get_recent_commits
from app.tools.logs import search_logs
from app.tools.memory import recall_incidents
from app.tools.metrics import query_metrics

logger = get_logger(__name__)

ToolFn = Callable[..., dict[str, Any]]


def _build_read_only_tools(
    db: Session,
    overrides: dict[str, ToolFn] | None = None,
) -> dict[str, ToolFn]:
    """Return the allowlisted read-only tool map (with optional test overrides)."""
    tools: dict[str, ToolFn] = {
        "search_logs": lambda **kw: search_logs(**kw),
        "query_metrics": lambda **kw: query_metrics(**kw),
        "get_recent_commits": lambda **kw: get_recent_commits(**kw),
        "inspect_database": lambda **kw: inspect_database(db=db, **kw),
        "recall_incidents": lambda **kw: recall_incidents(db=db, **kw),
    }
    if overrides:
        tools.update(overrides)
    return tools


def build_investigation_graph(
    db: Session,
    model_client: AgentModelClient,
    tool_overrides: dict[str, ToolFn] | None = None,
):
    """Compile the LangGraph StateGraph for incident investigation."""
    tools = _build_read_only_tools(db, tool_overrides)

    def plan_node(state: AgentState) -> dict[str, Any]:
        if state["step_count"] >= state["max_steps"]:
            logger.warning("Incident %s hit max_steps=%d", state["incident_id"], state["max_steps"])
            return {"next_tool": None, "done": True}
        if state["total_cost"] >= state["max_cost"]:
            logger.warning("Incident %s hit max_cost=%.4f", state["incident_id"], state["max_cost"])
            return {"next_tool": None, "done": True}

        turn = model_client.plan_next_step(dict(state))
        new_tokens = state["total_tokens"] + turn.tokens
        new_cost = round(state["total_cost"] + turn.cost, 6)

        if turn.tool_call is None:
            return {
                "total_tokens": new_tokens,
                "total_cost": new_cost,
                "next_tool": None,
                "done": True,
            }
        return {
            "total_tokens": new_tokens,
            "total_cost": new_cost,
            "next_tool": turn.tool_call,
            "done": False,
        }

    def tool_node(state: AgentState) -> dict[str, Any]:
        call = state["next_tool"] or {}
        tool_name = call.get("tool", "")
        tool_input = call.get("input", {})
        next_step_num = state["step_count"] + 1

        tool_fn = tools.get(tool_name)
        if tool_fn is None:
            output: dict[str, Any] = {
                "error": f"Tool '{tool_name}' is not allowed or requires human approval."
            }
        else:
            try:
                output = tool_fn(**tool_input)
            except Exception as exc:  # noqa: BLE001
                output = {"error": f"Tool '{tool_name}' failed: {exc}"}

        observation = {"step": next_step_num, "tool": tool_name, "input": tool_input, "output": output}

        # Persist every step immediately so a crashed worker can resume cleanly.
        db_step = AgentStep(
            incident_id=state["incident_id"],
            step_number=next_step_num,
            tool=tool_name,
            input=tool_input,
            output=output,
            tokens=state["total_tokens"],
            cost=state["total_cost"],
        )
        db.add(db_step)
        db.commit()

        return {
            "step_count": next_step_num,
            "observations": [*state["observations"], observation],
            "next_tool": None,
        }

    def synthesize_node(state: AgentState) -> dict[str, Any]:
        turn = model_client.synthesize_report(dict(state))
        validated = DiagnosisReport.model_validate(turn.report or {})
        report_dict = validated.model_dump()

        new_tokens = state["total_tokens"] + turn.tokens
        new_cost = round(state["total_cost"] + turn.cost, 6)

        db_step = AgentStep(
            incident_id=state["incident_id"],
            step_number=state["step_count"] + 1,
            tool="synthesize_report",
            input={"model": turn.model_name, "observation_count": len(state["observations"])},
            output=report_dict,
            tokens=turn.tokens,
            cost=turn.cost,
        )
        db.add(db_step)
        db.commit()

        return {
            "total_tokens": new_tokens,
            "total_cost": new_cost,
            "report": report_dict,
            "done": True,
        }

    def route_after_plan(state: AgentState) -> str:
        if state["done"] or state["next_tool"] is None:
            return "synthesize"
        return "execute_tool"

    graph = StateGraph(AgentState)
    graph.add_node("plan", plan_node)
    graph.add_node("execute_tool", tool_node)
    graph.add_node("synthesize", synthesize_node)

    graph.set_entry_point("plan")
    graph.add_conditional_edges(
        "plan",
        route_after_plan,
        {"execute_tool": "execute_tool", "synthesize": "synthesize"},
    )
    graph.add_edge("execute_tool", "plan")
    graph.add_edge("synthesize", END)
    return graph.compile()


def run_investigation(
    incident_id: str,
    db: Session,
    model_client: AgentModelClient | None = None,
    tool_overrides: dict[str, ToolFn] | None = None,
    max_steps: int | None = None,
    max_cost: float | None = None,
) -> DiagnosisReport:
    """Run or resume an incident investigation and save the final DiagnosisReport."""
    settings = get_settings()
    incident = db.scalar(select(Incident).where(Incident.id == incident_id))
    if incident is None:
        raise ValueError(f"Incident '{incident_id}' not found")

    if model_client is None:
        model_client = OpenAICompatibleClient() if settings.llm_api_key else FakeModelClient()

    # Load any previously persisted steps to support crash-resume.
    existing_steps = db.scalars(
        select(AgentStep)
        .where(AgentStep.incident_id == incident_id, AgentStep.tool != "synthesize_report")
        .order_by(AgentStep.step_number)
    ).all()

    observations = [
        {
            "step": s.step_number,
            "tool": s.tool,
            "input": s.input,
            "output": s.output,
        }
        for s in existing_steps
    ]
    resumed_step_count = existing_steps[-1].step_number if existing_steps else 0
    resumed_tokens = existing_steps[-1].tokens if existing_steps else 0
    resumed_cost = existing_steps[-1].cost if existing_steps else 0.0

    incident.status = "investigating"
    db.commit()

    initial_state: AgentState = {
        "incident_id": incident.id,
        "service_name": incident.service.name,
        "repo_url": incident.service.repo_url,
        "alert": incident.alert,
        "step_count": resumed_step_count,
        "max_steps": max_steps if max_steps is not None else settings.agent_max_steps,
        "total_tokens": resumed_tokens,
        "total_cost": resumed_cost,
        "max_cost": max_cost if max_cost is not None else settings.agent_max_cost_usd,
        "observations": observations,
        "next_tool": None,
        "done": False,
        "report": None,
    }

    compiled = build_investigation_graph(db, model_client, tool_overrides=tool_overrides)
    final_state = compiled.invoke(initial_state)

    report = DiagnosisReport.model_validate(final_state["report"])
    incident.root_cause = report.cause
    incident.evidence = report.evidence
    incident.confidence = report.confidence
    incident.proposed_action = report.proposed_action.model_dump()
    incident.status = (
        "awaiting_approval"
        if report.proposed_action.action_type != "none"
        else "completed"
    )
    db.commit()
    return report
