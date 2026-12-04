"""LLM client abstraction, model routing, and fake model for fast/free CI."""

from dataclasses import dataclass
import json
from typing import Any, Protocol

import httpx

from app.agent.prompts import SYSTEM_PROMPT
from app.core.config import get_settings

# Approximate per-1k-token pricing (USD) for cost tracking and budget enforcement.
MODEL_COST_PER_1K_TOKENS: dict[str, float] = {
    "gpt-4o-mini": 0.0003,
    "gpt-4o": 0.005,
    "fake-fast": 0.0001,
    "fake-strong": 0.001,
}


@dataclass
class ModelTurnResult:
    """Normalized output from either planning a tool call or synthesizing a report."""

    model_name: str
    tokens: int
    cost: float
    tool_call: dict[str, Any] | None = None
    report: dict[str, Any] | None = None


class AgentModelClient(Protocol):
    """Protocol implemented by real and fake LLM clients."""

    def plan_next_step(self, state: dict[str, Any]) -> ModelTurnResult:
        """Choose the next read-only tool to call, or signal ready to synthesize."""

    def synthesize_report(self, state: dict[str, Any]) -> ModelTurnResult:
        """Produce the final structured DiagnosisReport from collected observations."""


class ModelRouter:
    """Selects fast/cheap models for tool-gathering and strong models for final synthesis."""

    def __init__(self, fast_model: str | None = None, strong_model: str | None = None) -> None:
        settings = get_settings()
        self.fast_model = fast_model or settings.llm_fast_model
        self.strong_model = strong_model or settings.llm_strong_model

    def select_model(self, phase: str) -> str:
        """Route tool planning to fast_model and final synthesis to strong_model."""
        if phase == "synthesize":
            return self.strong_model
        return self.fast_model

    @staticmethod
    def estimate_cost(model_name: str, tokens: int) -> float:
        rate = MODEL_COST_PER_1K_TOKENS.get(model_name, 0.001)
        return round((tokens / 1000.0) * rate, 6)


class FakeModelClient:
    """Deterministic offline model used for tests, CI, and local dev without API keys."""

    def __init__(self, force_infinite_loop: bool = False, force_weak_evidence: bool = False) -> None:
        self.force_infinite_loop = force_infinite_loop
        self.force_weak_evidence = force_weak_evidence
        self.router = ModelRouter(fast_model="fake-fast", strong_model="fake-strong")

    def plan_next_step(self, state: dict[str, Any]) -> ModelTurnResult:
        model = self.router.select_model("plan")
        tokens = 120
        cost = self.router.estimate_cost(model, tokens)

        if self.force_infinite_loop:
            return ModelTurnResult(
                model_name=model,
                tokens=tokens,
                cost=cost,
                tool_call={
                    "tool": "search_logs",
                    "input": {"service_name": state["service_name"], "query": "ERROR"},
                },
            )

        called_tools = [obs["tool"] for obs in state["observations"]]
        if "search_logs" not in called_tools:
            return ModelTurnResult(
                model_name=model,
                tokens=tokens,
                cost=cost,
                tool_call={
                    "tool": "search_logs",
                    "input": {"service_name": state["service_name"], "query": "ERROR"},
                },
            )
        if "query_metrics" not in called_tools:
            return ModelTurnResult(
                model_name=model,
                tokens=tokens,
                cost=cost,
                tool_call={
                    "tool": "query_metrics",
                    "input": {"service_name": state["service_name"], "metric_preset": "error_rate"},
                },
            )
        if "get_recent_commits" not in called_tools:
            return ModelTurnResult(
                model_name=model,
                tokens=tokens,
                cost=cost,
                tool_call={
                    "tool": "get_recent_commits",
                    "input": {"repo_url": state["repo_url"], "limit": 3},
                },
            )
        return ModelTurnResult(model_name=model, tokens=tokens, cost=cost, tool_call=None)

    def synthesize_report(self, state: dict[str, Any]) -> ModelTurnResult:
        model = self.router.select_model("synthesize")
        tokens = 250
        cost = self.router.estimate_cost(model, tokens)

        if self.force_weak_evidence:
            return ModelTurnResult(
                model_name=model,
                tokens=tokens,
                cost=cost,
                report={
                    "cause": "cause unknown",
                    "evidence": ["No clear error logs or metric anomalies found."],
                    "confidence": 0.2,
                    "proposed_action": {"action_type": "none", "summary": "Needs manual triage"},
                },
            )

        joined_obs = json.dumps(state["observations"]).lower()
        if "tax_rate" in joined_obs or "bad_config" in joined_obs:
            report = {
                "cause": "Missing TAX_RATE configuration key in checkout path.",
                "evidence": [
                    "Logs show KeyError: 'TAX_RATE' on /checkout.",
                    "Recent commit modified runtime configuration.",
                ],
                "confidence": 0.92,
                "proposed_action": {
                    "action_type": "open_pull_request",
                    "summary": "Restore default TAX_RATE=0.08 in config.",
                    "target_file": "demo_services/orders_api/app.py",
                },
            }
        elif "slow_query" in joined_obs or "full table scan" in joined_obs:
            report = {
                "cause": "Unindexed slow query on orders table causing high latency.",
                "evidence": ["Logs warn of full table scan on /orders."],
                "confidence": 0.88,
                "proposed_action": {
                    "action_type": "open_pull_request",
                    "summary": "Add index on orders lookup column.",
                },
            }
        else:
            report = {
                "cause": "cause unknown",
                "evidence": ["Insufficient diagnostic evidence in collected tool outputs."],
                "confidence": 0.25,
                "proposed_action": {"action_type": "none", "summary": "Escalate to human engineer."},
            }

        return ModelTurnResult(model_name=model, tokens=tokens, cost=cost, report=report)


class OpenAICompatibleClient:
    """Real LLM client calling an OpenAI-compatible chat completions API."""

    def __init__(self, api_key: str | None = None, base_url: str | None = None) -> None:
        settings = get_settings()
        self.api_key = api_key or settings.llm_api_key
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.router = ModelRouter()

    def _chat(self, model: str, user_prompt: str) -> tuple[str, int]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        content = data["choices"][0]["message"]["content"]
        tokens = data.get("usage", {}).get("total_tokens", 300)
        return content, tokens

    def plan_next_step(self, state: dict[str, Any]) -> ModelTurnResult:
        model = self.router.select_model("plan")
        prompt = (
            f"Incident alert: {json.dumps(state['alert'])}\n"
            f"Service: {state['service_name']} (repo: {state['repo_url']})\n"
            f"Observations so far: {json.dumps(state['observations'])}\n"
            'Respond in JSON: {"tool": "<name or null>", "input": {...}}'
        )
        raw, tokens = self._chat(model, prompt)
        parsed = json.loads(raw)
        tool_name = parsed.get("tool")
        tool_call = {"tool": tool_name, "input": parsed.get("input", {})} if tool_name else None
        return ModelTurnResult(
            model_name=model,
            tokens=tokens,
            cost=self.router.estimate_cost(model, tokens),
            tool_call=tool_call,
        )

    def synthesize_report(self, state: dict[str, Any]) -> ModelTurnResult:
        model = self.router.select_model("synthesize")
        prompt = (
            f"Incident alert: {json.dumps(state['alert'])}\n"
            f"Observations: {json.dumps(state['observations'])}\n"
            "Return JSON matching DiagnosisReport: "
            '{"cause": str, "evidence": [str], "confidence": float, '
            '"proposed_action": {"action_type": "open_pull_request"|"rollback"|"none", "summary": str}}'
        )
        raw, tokens = self._chat(model, prompt)
        return ModelTurnResult(
            model_name=model,
            tokens=tokens,
            cost=self.router.estimate_cost(model, tokens),
            report=json.loads(raw),
        )
