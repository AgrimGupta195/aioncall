"""Tests for Day 5 LangGraph agent, model routing, caps, and crash-resume."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.graph import run_investigation
from app.agent.models import FakeModelClient, ModelRouter
from app.db.models import AgentStep, Incident, Service


def _seed_incident(db: Session) -> Incident:
    svc = Service(name="orders-api", repo_url="https://github.com/example/orders-api")
    db.add(svc)
    db.flush()

    inc = Incident(
        service_id=svc.id,
        alert={"title": "500 spike on /checkout", "severity": "critical"},
        status="queued",
    )
    db.add(inc)
    db.commit()
    db.refresh(inc)
    return inc


def test_model_router_selects_fast_and_strong_models() -> None:
    router = ModelRouter(fast_model="gpt-4o-mini", strong_model="gpt-4o")
    assert router.select_model("plan") == "gpt-4o-mini"
    assert router.select_model("synthesize") == "gpt-4o"


def test_agent_diagnoses_bad_config_and_persists_steps(db_session: Session) -> None:
    inc = _seed_incident(db_session)
    overrides = {
        "search_logs": lambda **_: {"logs": "ERROR KeyError: 'TAX_RATE' on /checkout"},
        "query_metrics": lambda **_: {"results": [{"value": [1700, "0.45"]}]},
        "get_recent_commits": lambda **_: {"commits": [{"sha": "abc123", "message": "config edit"}]},
    }

    report = run_investigation(
        inc.id,
        db=db_session,
        model_client=FakeModelClient(),
        tool_overrides=overrides,
    )
    assert "TAX_RATE" in report.cause
    assert report.confidence >= 0.8
    assert report.proposed_action.action_type == "open_pull_request"

    db_session.refresh(inc)
    assert inc.status == "awaiting_approval"

    steps = db_session.scalars(
        select(AgentStep).where(AgentStep.incident_id == inc.id)
    ).all()
    assert len(steps) == 4  # 3 tool calls + 1 synthesize_report


def test_agent_enforces_15_step_cap(db_session: Session) -> None:
    inc = _seed_incident(db_session)
    overrides = {"search_logs": lambda **_: {"logs": "generic error"}}

    run_investigation(
        inc.id,
        db=db_session,
        model_client=FakeModelClient(force_infinite_loop=True),
        tool_overrides=overrides,
        max_steps=15,
    )
    tool_steps = db_session.scalars(
        select(AgentStep).where(
            AgentStep.incident_id == inc.id,
            AgentStep.tool != "synthesize_report",
        )
    ).all()
    assert len(tool_steps) == 15


def test_agent_enforces_cost_budget(db_session: Session) -> None:
    inc = _seed_incident(db_session)
    overrides = {"search_logs": lambda **_: {"logs": "generic error"}}

    run_investigation(
        inc.id,
        db=db_session,
        model_client=FakeModelClient(force_infinite_loop=True),
        tool_overrides=overrides,
        max_steps=15,
        max_cost=0.00005,
    )
    tool_steps = db_session.scalars(
        select(AgentStep).where(
            AgentStep.incident_id == inc.id,
            AgentStep.tool != "synthesize_report",
        )
    ).all()
    assert len(tool_steps) == 1


def test_agent_returns_cause_unknown_when_evidence_is_weak(db_session: Session) -> None:
    inc = _seed_incident(db_session)
    overrides = {
        "search_logs": lambda **_: {"logs": "No logs found."},
        "query_metrics": lambda **_: {"results": []},
        "get_recent_commits": lambda **_: {"commits": []},
    }

    report = run_investigation(
        inc.id,
        db=db_session,
        model_client=FakeModelClient(force_weak_evidence=True),
        tool_overrides=overrides,
    )
    assert report.cause == "cause unknown"
    assert report.confidence <= 0.3
    assert report.proposed_action.action_type == "none"

    db_session.refresh(inc)
    assert inc.status == "completed"


def test_agent_resumes_from_saved_steps_after_crash(db_session: Session) -> None:
    inc = _seed_incident(db_session)
    # Simulate a previous worker that crashed after completing step 1 & step 2.
    db_session.add_all(
        [
            AgentStep(
                incident_id=inc.id,
                step_number=1,
                tool="search_logs",
                input={"service_name": "orders-api"},
                output={"logs": "KeyError: 'TAX_RATE'"},
                tokens=120,
                cost=0.000012,
            ),
            AgentStep(
                incident_id=inc.id,
                step_number=2,
                tool="query_metrics",
                input={"service_name": "orders-api"},
                output={"results": [{"value": [1700, "0.5"]}]},
                tokens=240,
                cost=0.000024,
            ),
        ]
    )
    db_session.commit()

    called_tools: list[str] = []
    overrides = {
        "search_logs": lambda **_: called_tools.append("search_logs") or {"logs": ""},
        "query_metrics": lambda **_: called_tools.append("query_metrics") or {"results": []},
        "get_recent_commits": lambda **_: (
            called_tools.append("get_recent_commits") or {"commits": []}
        ),
    }

    report = run_investigation(
        inc.id,
        db=db_session,
        model_client=FakeModelClient(),
        tool_overrides=overrides,
    )
    # Must NOT re-run steps 1 & 2; only step 3 (get_recent_commits) should run.
    assert called_tools == ["get_recent_commits"]
    assert "TAX_RATE" in report.cause
