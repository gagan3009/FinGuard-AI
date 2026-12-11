from datetime import UTC, datetime

import pytest

from finguard.controls.state_machine import apply_decision, require_human_analyst
from finguard.domain.models import (
    Case,
    CaseStatus,
    DispositionAction,
    Principal,
    PrincipalKind,
    Role,
)
from finguard.errors import AuthorizationError, DecisionValidationError, InvalidTransitionError

NOW = datetime(2026, 3, 31, 12, 0, tzinfo=UTC)
RATIONALE = "Shared devices and collector payees support this disposition."


def make_case(status: CaseStatus = CaseStatus.PENDING_REVIEW) -> Case:
    return Case(
        case_id="CASE-1",
        alert_id="ALR-1",
        account_id="ACC-1",
        status=status,
        created_at=NOW,
        created_by="agent-1",
        playbook_id="pb",
        playbook_version="1",
        playbook_hash="h",
        orchestrator="scripted",
    )


def person(roles, kind=PrincipalKind.HUMAN) -> Principal:
    return Principal(principal_id="p-1", display_name="P", kind=kind, roles=roles)


def test_given_human_analyst_when_deciding_then_case_takes_the_matching_status():
    # Arrange
    case = make_case()

    # Act
    decision = apply_decision(
        case, person([Role.ANALYST]), DispositionAction.ESCALATE, RATIONALE, clock=lambda: NOW
    )

    # Assert
    assert case.status == CaseStatus.ESCALATED
    assert case.decision == decision
    assert decision.decided_by == "p-1"


@pytest.mark.parametrize(
    ("action", "status"),
    [
        (DispositionAction.APPROVE, CaseStatus.APPROVED),
        (DispositionAction.ESCALATE, CaseStatus.ESCALATED),
        (DispositionAction.CLOSE, CaseStatus.CLOSED),
    ],
)
def test_given_each_action_when_applied_then_status_follows(action, status):
    # Arrange
    case = make_case()

    # Act
    apply_decision(case, person([Role.ANALYST]), action, RATIONALE)

    # Assert
    assert case.status == status


def test_given_service_principal_with_analyst_role_when_deciding_then_it_is_refused():
    # Arrange
    case = make_case()
    service = person([Role.ANALYST], kind=PrincipalKind.SERVICE)

    # Act & Assert
    with pytest.raises(AuthorizationError, match="human"):
        apply_decision(case, service, DispositionAction.CLOSE, RATIONALE)
    assert case.status == CaseStatus.PENDING_REVIEW


@pytest.mark.parametrize("roles", [[Role.AUDITOR], [Role.AGENT], []])
def test_given_human_without_analyst_role_when_deciding_then_it_is_refused(roles):
    # Act & Assert
    with pytest.raises(AuthorizationError, match="analyst"):
        require_human_analyst(person(roles))


@pytest.mark.parametrize("rationale", ["", "   ", "too short"])
def test_given_missing_or_short_rationale_when_deciding_then_it_is_refused(rationale):
    # Arrange
    case = make_case()

    # Act & Assert
    with pytest.raises(DecisionValidationError):
        apply_decision(case, person([Role.ANALYST]), DispositionAction.CLOSE, rationale)
    assert case.decision is None


@pytest.mark.parametrize(
    "status",
    [CaseStatus.APPROVED, CaseStatus.ESCALATED, CaseStatus.CLOSED, CaseStatus.FAILED],
)
def test_given_case_not_pending_review_when_deciding_then_transition_is_refused(status):
    # Arrange
    case = make_case(status)

    # Act & Assert
    with pytest.raises(InvalidTransitionError):
        apply_decision(case, person([Role.ANALYST]), DispositionAction.CLOSE, RATIONALE)


def test_given_same_inputs_when_deciding_on_two_cases_then_decision_ids_differ():
    # Arrange
    first, second = make_case(), make_case().model_copy(update={"case_id": "CASE-2"})
    analyst = person([Role.ANALYST])

    # Act
    d1 = apply_decision(first, analyst, DispositionAction.CLOSE, RATIONALE, clock=lambda: NOW)
    d2 = apply_decision(second, analyst, DispositionAction.CLOSE, RATIONALE, clock=lambda: NOW)

    # Assert
    assert d1.decision_id != d2.decision_id
