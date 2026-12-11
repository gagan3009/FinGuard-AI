"""Scripted playbook runner: deterministic tool execution, model-composed narrative."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from finguard.agent.playbook import Playbook
from finguard.agent.recommend import RULE_ENGINE_NAME, evaluate_criteria
from finguard.agent.session import RunSession
from finguard.agent.tools import ToolRegistry
from finguard.clock import utc_now
from finguard.domain.models import (
    Alert,
    InvestigationResult,
    NarrativeRequest,
    Principal,
)
from finguard.errors import InvestigationError, ToolNotAllowedError, describe_error
from finguard.evidence.store import EvidenceStore
from finguard.ports import ModelProvider, Telemetry


def resolve_args(args: dict[str, Any], variables: dict[str, str]) -> dict[str, Any]:
    """Substitute playbook variables ($alert_id, $account_id) into step arguments."""
    return {k: variables.get(v, v) if isinstance(v, str) else v for k, v in args.items()}


def case_scope(alert: Alert) -> dict[str, str]:
    """The only identifiers a tool may be given during the investigation of this alert."""
    return {"alert_id": alert.alert_id, "account_id": alert.account_id}


def finalize(
    session: RunSession,
    playbook: Playbook,
    model: ModelProvider,
    alert: Alert,
    case_id: str,
    orchestrator: str,
    timings: dict[str, float],
    clock: Callable[[], datetime],
) -> InvestigationResult:
    """Compute the recommendation, store it as evidence and compose the narrative."""
    t0 = time.perf_counter()
    recommendation, draft = evaluate_criteria(
        playbook,
        session.signals,
        session.graph_findings,
        session.store,
        subject_id=alert.account_id,
        called_tools=session.called_tools,
    )
    session.store.add(
        draft,
        tool=RULE_ENGINE_NAME,
        tool_args={"playbook": playbook.id, "version": playbook.version},
        retrieved_at=clock(),
    )
    timings["recommend"] = round((time.perf_counter() - t0) * 1000.0, 2)
    t0 = time.perf_counter()
    try:
        narrative = model.compose_narrative(
            NarrativeRequest(
                case_id=case_id,
                alert_id=alert.alert_id,
                account_id=alert.account_id,
                playbook_id=playbook.id,
                sections=playbook.sections,
                evidence=session.store.items(),
                recommendation=recommendation,
                policy_map=playbook.policy_map,
            )
        )
    except InvestigationError as exc:
        if not exc.run_trace:
            exc.run_trace = session.snapshot()
        raise
    timings["compose"] = round((time.perf_counter() - t0) * 1000.0, 2)
    return InvestigationResult(
        evidence=session.store.items(),
        signals=session.signals,
        graph=session.graph,
        graph_findings=session.graph_findings,
        policy_passages=session.passages,
        recommendation=recommendation,
        draft=narrative,
        run_trace=session.snapshot(),
        timings_ms=timings,
        orchestrator=orchestrator,
    )


class ScriptedPlaybookRunner:
    """Runs the playbook steps in order. The model only composes the narrative."""

    name = "scripted-playbook"

    def __init__(
        self,
        playbook: Playbook,
        registry: ToolRegistry,
        model: ModelProvider,
        *,
        telemetry: Telemetry | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.playbook = playbook
        self.registry = registry
        self.model = model
        self.telemetry = telemetry
        self.clock = clock

    def run(self, alert: Alert, principal: Principal, case_id: str) -> InvestigationResult:
        session = RunSession(
            self.playbook,
            self.registry,
            EvidenceStore(),
            clock=self.clock,
            scope=case_scope(alert),
        )
        variables = {"$alert_id": alert.alert_id, "$account_id": alert.account_id}
        timings: dict[str, float] = {}
        t0 = time.perf_counter()
        for step in self.playbook.steps:
            args = resolve_args(step.args, variables)
            try:
                if self.telemetry is not None:
                    with self.telemetry.span(f"tool.{step.tool}", step=step.id, case_id=case_id):
                        session.call(step.id, step.tool, args)
                else:
                    session.call(step.id, step.tool, args)
            except ToolNotAllowedError as exc:
                raise InvestigationError(
                    f"Playbook step {step.id} was refused: {exc}", run_trace=session.snapshot()
                ) from exc
            except Exception as exc:
                if step.required:
                    raise InvestigationError(
                        f"Required step {step.id} failed: {describe_error(exc)}",
                        run_trace=session.snapshot(),
                    ) from exc
        timings["collect_evidence"] = round((time.perf_counter() - t0) * 1000.0, 2)
        return finalize(
            session, self.playbook, self.model, alert, case_id, self.name, timings, self.clock
        )
