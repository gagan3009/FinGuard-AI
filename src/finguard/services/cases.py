"""Case service: runs an investigation, verifies it and records the analyst's decision.

Integrity rules
* A decision is audited before it is saved, so a decision can never exist without an audit event.
  If the save then fails, a rollback event says so. A crash between the two writes leaves an audit
  event whose decision id differs from the case's decision, which is visible to a reviewer.
* Writes to one case are serialised in this process, and the repository's revision check stops two
  processes from overwriting each other. A losing writer gets ConflictError, never a silent merge.
* Creating a case is idempotent. Retrying creation completes any audit events a crash left out,
  and re-runs a case that failed.
* Text that reaches the case record from outside (failure reasons) is sanitised first.
"""

from __future__ import annotations

import contextlib
import threading
import time
import weakref
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from typing import Any

from finguard.agent.playbook import Playbook
from finguard.clock import utc_now
from finguard.controls.sanitize import sanitize_untrusted
from finguard.controls.state_machine import apply_decision, require_human_analyst
from finguard.domain.canonical import canonical_json, short_hash, stable_numbers, to_jsonable
from finguard.domain.models import (
    Alert,
    AuditEvent,
    Case,
    CaseStatus,
    Decision,
    DispositionAction,
    InvestigationResult,
    Principal,
    Role,
    TimingEvent,
    ToolCallRecord,
    VerificationResult,
)
from finguard.errors import (
    AuthorizationError,
    ConflictError,
    FinGuardError,
    InvestigationError,
    describe_error,
)
from finguard.evidence.store import bundle_hash
from finguard.evidence.verifier import ClaimVerifier
from finguard.ports import AuditSink, CaseRepository, PlaybookRunner, SourceConnector, Telemetry

CREATOR_ROLES = frozenset({Role.ANALYST, Role.AGENT})
READER_ROLES = frozenset({Role.ANALYST, Role.AUDITOR, Role.AGENT})
TIMING_NAMES = frozenset({"case_opened", "context_complete"})
TIMING_MODES = frozenset({"poc", "baseline"})
FAILURE_REASON_LENGTH = 300
REPAIRED = "repaired"

Event = tuple[str, dict[str, Any]]


def _require(principal: Principal, roles: frozenset[Role], what: str) -> None:
    if not roles.intersection(principal.roles):
        raise AuthorizationError(f"Role not permitted to {what}")


def safe_failure_reason(exc: BaseException) -> str:
    """Failure text that is safe to persist: authored messages only, sanitised and bounded."""
    return sanitize_untrusted(describe_error(exc), max_len=FAILURE_REASON_LENGTH).text


def _identity(action: str, payload: dict[str, Any]) -> tuple[str, str]:
    core = {k: v for k, v in payload.items() if k != REPAIRED}
    return action, canonical_json(stable_numbers(to_jsonable(core)))


class CaseService:
    def __init__(
        self,
        *,
        source: SourceConnector,
        runner: PlaybookRunner,
        repository: CaseRepository,
        audit: AuditSink,
        playbook: Playbook,
        telemetry: Telemetry | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.source = source
        self.runner = runner
        self.repository = repository
        self.audit = audit
        self.playbook = playbook
        self.telemetry = telemetry
        self.clock = clock
        self._locks: weakref.WeakValueDictionary[str, threading.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._locks_guard = threading.Lock()

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._locks[key] = lock
            return lock

    def list_alerts(self, principal: Principal) -> list[tuple[Alert, Case | None]]:
        _require(principal, READER_ROLES, "list alerts")
        cases = {c.alert_id: c for c in self.repository.list()}
        return [(a, cases.get(a.alert_id)) for a in self.source.list_alerts()]

    def get_alert(self, alert_id: str, principal: Principal) -> Alert:
        _require(principal, READER_ROLES, "read alerts")
        return self.source.get_alert(alert_id)

    def create_case(self, alert_id: str, principal: Principal) -> Case:
        """Investigate an alert. The result is a case pending human review, never a decision."""
        _require(principal, CREATOR_ROLES, "create cases")
        with self._lock_for(f"alert:{alert_id}"):
            existing = self.repository.get_by_alert(alert_id)
            if existing is not None and existing.status != CaseStatus.FAILED:
                self._repair_audit(existing, principal)
                return existing
            return self._investigate(alert_id, principal, existing)

    def _investigate(self, alert_id: str, principal: Principal, previous: Case | None) -> Case:
        alert = self.source.get_alert(alert_id)
        case_id = f"CASE-{short_hash({'alert': alert_id, 'playbook': self.playbook.content_hash()}, 8).upper()}"
        self.audit.append(
            principal,
            "case.create.requested",
            case_id=case_id,
            payload={
                "alert_id": alert_id,
                "orchestrator": self.runner.name,
                "retry": previous is not None,
                "playbook": {
                    "id": self.playbook.id,
                    "version": self.playbook.version,
                    "hash": self.playbook.content_hash(),
                },
            },
        )
        started = time.perf_counter()
        try:
            result = self.runner.run(alert, principal, case_id)
            case = self._assemble(alert, case_id, principal, result, started)
        except Exception as exc:
            case = self._failed_case(alert, case_id, principal, exc)
        if previous is not None and previous.case_id == case_id:
            case.revision = previous.revision
        return self._persist(case, alert_id, principal)

    def _assemble(
        self,
        alert: Alert,
        case_id: str,
        principal: Principal,
        result: InvestigationResult,
        started: float,
    ) -> Case:
        verify_start = time.perf_counter()
        verifier = ClaimVerifier(
            result.evidence,
            result.signals,
            result.recommendation,
            [s.key for s in self.playbook.sections],
        )
        narrative = verifier.verify(result.draft)
        timings = dict(result.timings_ms)
        timings["verify"] = round((time.perf_counter() - verify_start) * 1000.0, 2)
        timings["total"] = round((time.perf_counter() - started) * 1000.0, 2)
        return Case(
            case_id=case_id,
            alert_id=alert.alert_id,
            account_id=alert.account_id,
            status=CaseStatus.PENDING_REVIEW,
            created_at=self.clock(),
            created_by=principal.principal_id,
            playbook_id=self.playbook.id,
            playbook_version=self.playbook.version,
            playbook_hash=self.playbook.content_hash(),
            orchestrator=result.orchestrator,
            evidence=result.evidence,
            signals=result.signals,
            graph=result.graph,
            graph_findings=result.graph_findings,
            policy_passages=result.policy_passages,
            narrative=narrative,
            recommendation=result.recommendation,
            run_trace=result.run_trace,
            timings_ms=timings,
            evidence_bundle_hash=bundle_hash(result.evidence),
            synthetic=getattr(self.source, "synthetic", False) is True,
        )

    def _failed_case(
        self, alert: Alert, case_id: str, principal: Principal, exc: BaseException
    ) -> Case:
        trace = [r for r in getattr(exc, "run_trace", []) if isinstance(r, ToolCallRecord)]
        return Case(
            case_id=case_id,
            alert_id=alert.alert_id,
            account_id=alert.account_id,
            status=CaseStatus.FAILED,
            created_at=self.clock(),
            created_by=principal.principal_id,
            playbook_id=self.playbook.id,
            playbook_version=self.playbook.version,
            playbook_hash=self.playbook.content_hash(),
            orchestrator=self.runner.name,
            failure_reason=safe_failure_reason(exc),
            run_trace=trace,
            synthetic=getattr(self.source, "synthetic", False) is True,
        )

    def _persist(self, case: Case, alert_id: str, principal: Principal) -> Case:
        """Save a new case, then record its audit events. A lost race returns the winner."""
        try:
            self.repository.save(case)
        except ConflictError:
            self.audit.append(
                principal,
                "case.create.superseded",
                case_id=case.case_id,
                payload={"alert_id": alert_id},
            )
            return self.repository.get(case.case_id)
        except Exception as exc:
            with contextlib.suppress(Exception):
                self.audit.append(
                    principal,
                    "case.create.not_persisted",
                    case_id=case.case_id,
                    payload={"alert_id": alert_id, "reason": type(exc).__name__},
                )
            raise
        self._append(principal, case.case_id, self._expected_events(case))
        if self.telemetry is not None:
            for stage, ms in case.timings_ms.items():
                self.telemetry.record_metric("finguard.stage.duration_ms", ms, stage=stage)
        return case

    def _append(
        self, principal: Principal, case_id: str, events: list[Event], *, repaired: bool = False
    ) -> None:
        for action, payload in events:
            self.audit.append(
                principal,
                action,
                case_id=case_id,
                payload={**payload, REPAIRED: True} if repaired else payload,
            )

    def _expected_events(self, case: Case) -> list[Event]:
        """The audit events that describe how a case came to be submitted or failed."""
        tools = Counter(r.tool for r in case.run_trace)
        refused = sum(1 for r in case.run_trace if not r.allowed)
        if case.status == CaseStatus.FAILED:
            return [
                (
                    "case.failed",
                    {
                        "reason": case.failure_reason,
                        "tool_calls": dict(sorted(tools.items())),
                        "refused_calls": refused,
                    },
                )
            ]
        if case.narrative is None or case.recommendation is None:
            raise InvestigationError("A submitted case requires a narrative and a recommendation")
        events: list[Event] = [
            (
                "evidence.collected",
                {
                    "evidence_count": len(case.evidence),
                    "bundle_hash": case.evidence_bundle_hash,
                    "tool_calls": dict(sorted(tools.items())),
                    "refused_calls": refused,
                },
            )
        ]
        events += [
            (
                "security.untrusted_content_flagged",
                {"evidence_id": item.evidence_id, "flags": item.flags},
            )
            for item in case.evidence
            if item.flags
        ]
        events += [
            (
                "narrative.claim_removed",
                {
                    "claim_id": removed.claim.claim_id,
                    "severity": removed.claim.severity.value,
                    "reasons": removed.reasons,
                    "text_sha256": removed.text_sha256,
                },
            )
            for removed in case.narrative.removed
        ]
        report = case.narrative.report
        events.append(
            (
                "case.submitted_for_review",
                {
                    "bundle_hash": case.evidence_bundle_hash,
                    "recommended_action": case.recommendation.action.value,
                    "criteria_met": case.recommendation.criteria_met,
                    "criteria_unevaluated": case.recommendation.criteria_unevaluated,
                    "claims_accepted": report.accepted_claims,
                    "claims_removed": report.removed_claims,
                    "citation_coverage": report.citation_coverage,
                    "narrative_provider": case.narrative.provider,
                },
            )
        )
        return events

    def _repair_audit(self, case: Case, principal: Principal) -> None:
        """Complete the audit trail of a case whose creation was interrupted after the save."""
        present = {_identity(e.action, e.payload) for e in self.audit.events(case.case_id)}
        missing = [
            (action, payload)
            for action, payload in self._expected_events(case)
            if _identity(action, payload) not in present
        ]
        self._append(principal, case.case_id, missing, repaired=True)

    def get_case(self, case_id: str, principal: Principal) -> Case:
        _require(principal, READER_ROLES, "read cases")
        return self.repository.get(case_id)

    def list_cases(self, principal: Principal, status: CaseStatus | None = None) -> list[Case]:
        _require(principal, READER_ROLES, "list cases")
        return self.repository.list(status=status)

    def decide(
        self, case_id: str, principal: Principal, action: DispositionAction, rationale: str
    ) -> Decision:
        """Record the analyst's disposition. Only a human analyst can reach this outcome."""
        require_human_analyst(principal)
        with self._lock_for(f"case:{case_id}"):
            case = self.repository.get(case_id)
            decision = apply_decision(case, principal, action, rationale, clock=self.clock)
            recommended = case.recommendation.action.value if case.recommendation else None
            agrees = action == DispositionAction.APPROVE or action.value == recommended
            self.audit.append(
                principal,
                "case.decision",
                case_id=case_id,
                payload={
                    "decision_id": decision.decision_id,
                    "action": action.value,
                    "rationale": decision.rationale,
                    "recommended_action": recommended,
                    "agrees_with_recommendation": agrees,
                    "roles": sorted(r.value for r in principal.roles),
                },
            )
            try:
                self.repository.save(case)
            except Exception as exc:
                with contextlib.suppress(Exception):
                    self.audit.append(
                        principal,
                        "case.decision.rolled_back",
                        case_id=case_id,
                        payload={"decision_id": decision.decision_id, "reason": type(exc).__name__},
                    )
                raise
        return decision

    def record_timing(
        self, case_id: str, principal: Principal, name: str, mode: str = "poc"
    ) -> Case:
        _require(principal, frozenset({Role.ANALYST}), "record timing")
        if name not in TIMING_NAMES or mode not in TIMING_MODES:
            raise FinGuardError(f"Unknown timing event: {name} ({mode})")
        with self._lock_for(f"case:{case_id}"):
            case = self.repository.get(case_id)
            case.timing_events.append(
                TimingEvent(name=name, at=self.clock(), actor=principal.principal_id, mode=mode)
            )
            self.repository.save(case)
        return case

    def audit_events(self, case_id: str, principal: Principal) -> list[AuditEvent]:
        _require(principal, frozenset({Role.ANALYST, Role.AUDITOR}), "read the audit trail")
        return self.audit.events(case_id)

    def verify_audit(self, principal: Principal) -> VerificationResult:
        _require(principal, frozenset({Role.ANALYST, Role.AUDITOR}), "verify the audit trail")
        return self.audit.verify()

    def audit_summary(self) -> dict[str, Any]:
        result = self.audit.verify()
        return {"valid": result.valid, "events": result.events_checked, "head": result.head_hash}
