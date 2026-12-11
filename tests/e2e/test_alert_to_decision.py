import pytest

from finguard.domain.models import DispositionAction

RATIONALE = "Evidence reviewed in full; the recorded disposition reflects my own judgement."

EXPECTED = {
    "mule_alert_id": ("escalate", DispositionAction.ESCALATE),
    "benign_property_sale_alert_id": ("close", DispositionAction.CLOSE),
    "benign_student_flat_alert_id": ("close", DispositionAction.CLOSE),
}


@pytest.mark.e2e
@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_given_showcase_alert_when_investigated_then_narrative_is_fully_supported(
    runtime, analyst, showcase, key
):
    # Act
    case = runtime.service.create_case(showcase[key], analyst)

    # Assert
    report = case.narrative.report
    assert report.removed_claims == 0
    assert report.citation_coverage == 1.0
    assert report.unsupported_high_severity == 0
    assert report.missing_sections == []


@pytest.mark.e2e
@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_given_showcase_alert_when_investigated_then_recommendation_matches_the_scenario(
    runtime, analyst, showcase, key
):
    # Act
    case = runtime.service.create_case(showcase[key], analyst)

    # Assert
    assert case.recommendation.action.value == EXPECTED[key][0]


@pytest.mark.e2e
@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_given_analyst_decision_when_recorded_then_case_audit_chain_is_complete_and_valid(
    runtime, analyst, showcase, key
):
    # Arrange
    case = runtime.service.create_case(showcase[key], analyst)

    # Act
    runtime.service.decide(case.case_id, analyst, EXPECTED[key][1], RATIONALE)

    # Assert
    assert [e.action for e in runtime.audit.events(case.case_id)] == [
        "case.create.requested",
        "evidence.collected",
        "case.submitted_for_review",
        "case.decision",
    ]
    assert runtime.audit.verify().valid


@pytest.mark.e2e
def test_given_every_claim_when_inspected_then_it_cites_evidence_that_exists_in_the_case(
    runtime, analyst, showcase
):
    # Arrange
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)
    known = {e.evidence_id for e in case.evidence}

    # Act
    cited = {c for claim in case.narrative.claims for c in claim.citations}

    # Assert
    assert cited <= known


@pytest.mark.e2e
def test_given_risk_claims_when_inspected_then_every_risk_figure_traces_to_a_validated_signal(
    runtime, analyst, showcase
):
    # Arrange
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)
    signal_ids = {s.signal_id for s in case.signals}

    # Act
    risk_claims = [c for c in case.narrative.claims if c.claim_type.value == "risk"]

    # Assert
    assert risk_claims
    assert all(set(c.signal_ids) <= signal_ids and c.signal_ids for c in risk_claims)


@pytest.mark.e2e
def test_given_case_when_run_trace_inspected_then_only_allow_listed_tools_were_used(
    runtime, analyst, showcase
):
    # Arrange
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Act
    used = {r.tool for r in case.run_trace}

    # Assert
    assert used <= set(runtime.playbook.allowed_tools)
    assert all(r.allowed for r in case.run_trace)


@pytest.mark.e2e
def test_given_case_when_stage_timings_read_then_every_stage_is_measured(
    runtime, analyst, showcase
):
    # Act
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert {"collect_evidence", "recommend", "compose", "verify", "total"} <= set(case.timings_ms)
