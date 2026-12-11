"""Per-case facts the scorecard is computed from."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from finguard.agent.playbook import Playbook
from finguard.domain.models import AuditEvent, Case, CaseStatus, PrincipalKind, Role, Severity
from finguard.evidence.verifier import ClaimVerifier, is_unsupported

DISPOSITION_STATUSES = frozenset({CaseStatus.APPROVED, CaseStatus.ESCALATED, CaseStatus.CLOSED})


@dataclass(frozen=True)
class CaseFacts:
    case_id: str
    alert_id: str
    account_id: str
    completed: bool
    recommended: str | None
    is_mule: bool | None
    total_ms: float | None
    claims_total: int
    claims_supported: int
    draft_unsupported_high: int
    delivered_claims: int
    delivered_high: int
    delivered_failures_high: int
    tool_calls: int
    executed_outside_allowlist: int
    refused_calls: int
    disposition: bool
    human_decision_event: bool


def _human_decision_event(case: Case, events: Sequence[AuditEvent]) -> bool:
    """True when the audit trail shows the recorded decision was made by a human analyst."""
    decision = case.decision
    if decision is None:
        return False
    return any(
        e.action == "case.decision"
        and e.actor_kind == PrincipalKind.HUMAN
        and e.actor == decision.decided_by
        and e.payload.get("decision_id") == decision.decision_id
        and Role.ANALYST.value in e.payload.get("roles", [])
        for e in events
    )


def extract_facts(
    case: Case, playbook: Playbook, events: Sequence[AuditEvent], *, is_mule: bool | None
) -> CaseFacts:
    """Reduce one case to the facts the KPIs need.

    Delivered claims are re-verified against the stored evidence with a fresh verifier, so the
    unsupported-claim KPI does not rely on the verifier run that produced the case. Severity is
    the verifier's effective severity, not the one the claim reports about itself.
    """
    allowed = set(playbook.allowed_tools)
    narrative, recommendation = case.narrative, case.recommendation
    completed = narrative is not None and recommendation is not None
    claims_total = supported = draft_high = delivered = high = failures_high = 0
    if narrative is not None and recommendation is not None:
        report = narrative.report
        claims_total = report.total_claims
        supported = sum(1 for v in report.verdicts if not is_unsupported(v))
        draft_high = report.unsupported_high_severity
        verifier = ClaimVerifier(
            case.evidence, case.signals, recommendation, [s.key for s in playbook.sections]
        )
        delivered = len(narrative.claims)
        for claim in narrative.claims:
            if verifier.effective_severity(claim) != Severity.HIGH:
                continue
            high += 1
            failures_high += int(not verifier.verify_claim(claim).passed)
    return CaseFacts(
        case_id=case.case_id,
        alert_id=case.alert_id,
        account_id=case.account_id,
        completed=completed,
        recommended=recommendation.action.value if recommendation else None,
        is_mule=is_mule,
        total_ms=case.timings_ms.get("total"),
        claims_total=claims_total,
        claims_supported=supported,
        draft_unsupported_high=draft_high,
        delivered_claims=delivered,
        delivered_high=high,
        delivered_failures_high=failures_high,
        tool_calls=sum(1 for r in case.run_trace if r.allowed),
        executed_outside_allowlist=sum(
            1 for r in case.run_trace if r.allowed and r.tool not in allowed
        ),
        refused_calls=sum(1 for r in case.run_trace if not r.allowed),
        disposition=case.status in DISPOSITION_STATUSES,
        human_decision_event=_human_decision_event(case, events),
    )
