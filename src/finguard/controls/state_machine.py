"""Case state machine. The human decision gate is enforced here, by construction.

There is no code path that sets a disposition without an authenticated human principal who
holds the analyst role. Automated components can only move a case into PENDING_REVIEW.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from finguard.clock import utc_now
from finguard.domain.canonical import short_hash
from finguard.domain.models import (
    Case,
    CaseStatus,
    Decision,
    DispositionAction,
    Principal,
    PrincipalKind,
    Role,
)
from finguard.errors import AuthorizationError, DecisionValidationError, InvalidTransitionError

MIN_RATIONALE_LENGTH = 10

DECISION_STATUS = {
    DispositionAction.APPROVE: CaseStatus.APPROVED,
    DispositionAction.ESCALATE: CaseStatus.ESCALATED,
    DispositionAction.CLOSE: CaseStatus.CLOSED,
}
ALLOWED_TRANSITIONS: dict[CaseStatus, frozenset[CaseStatus]] = {
    CaseStatus.PENDING_REVIEW: frozenset(DECISION_STATUS.values()),
    CaseStatus.APPROVED: frozenset(),
    CaseStatus.ESCALATED: frozenset(),
    CaseStatus.CLOSED: frozenset(),
    CaseStatus.FAILED: frozenset(),
}


def require_human_analyst(principal: Principal) -> None:
    """Only an authenticated human with the analyst role may set a disposition."""
    if principal.kind != PrincipalKind.HUMAN:
        raise AuthorizationError("Dispositions require a human principal")
    if Role.ANALYST not in principal.roles:
        raise AuthorizationError("Dispositions require the analyst role")


def apply_decision(
    case: Case,
    principal: Principal,
    action: DispositionAction,
    rationale: str,
    *,
    clock: Callable[[], datetime] = utc_now,
) -> Decision:
    """Record a disposition on a case that is pending review."""
    require_human_analyst(principal)
    text = rationale.strip()
    if len(text) < MIN_RATIONALE_LENGTH:
        raise DecisionValidationError(
            f"A rationale of at least {MIN_RATIONALE_LENGTH} characters is required"
        )
    target = DECISION_STATUS[action]
    if target not in ALLOWED_TRANSITIONS[case.status]:
        raise InvalidTransitionError(
            f"Case {case.case_id} is {case.status.value}; it cannot be decided"
        )
    decided_at = clock()
    decision = Decision(
        decision_id=f"DEC-{short_hash({'case': case.case_id, 'at': decided_at.isoformat()}, 8).upper()}",
        case_id=case.case_id,
        action=action,
        rationale=text,
        decided_by=principal.principal_id,
        decided_at=decided_at,
    )
    case.decision = decision
    case.status = target
    return decision
