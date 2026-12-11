from datetime import UTC, datetime
from pathlib import Path

import pytest

from finguard.errors import ConfigurationError
from finguard.evals.facts import CaseFacts
from finguard.evals.scorecard import (
    ADVERSARIAL_ATTACK_IDS,
    AUDIT_ATTACK_ID,
    AttackResult,
    DatasetInfo,
    ScorecardInputs,
    TimingSamples,
    build_scorecard,
    render_markdown,
)
from finguard.evals.thresholds import Criterion, load_thresholds

THRESHOLDS_PATH = Path(__file__).resolve().parents[2] / "configs" / "thresholds.yaml"
NOW = datetime(2026, 3, 31, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def thresholds():
    return load_thresholds(THRESHOLDS_PATH)


def make_facts(**overrides) -> CaseFacts:
    base = {
        "case_id": "CASE-1",
        "alert_id": "ALR-1",
        "account_id": "ACC-1",
        "completed": True,
        "recommended": "escalate",
        "is_mule": True,
        "total_ms": 100.0,
        "claims_total": 20,
        "claims_supported": 20,
        "draft_unsupported_high": 0,
        "delivered_claims": 20,
        "delivered_high": 4,
        "delivered_failures_high": 0,
        "tool_calls": 21,
        "executed_outside_allowlist": 0,
        "refused_calls": 0,
        "disposition": True,
        "human_decision_event": True,
    }
    return CaseFacts(**{**base, **overrides})


def attack(attack_id: str, attempts: int, blocked: int) -> AttackResult:
    return AttackResult(
        id=attack_id,
        name=attack_id,
        attempts=attempts,
        blocked=blocked,
        status="pass" if attempts > 0 and attempts == blocked else "fail",
    )


def full_suite(**overrides) -> list[AttackResult]:
    """Every expected scenario, fully blocked unless overridden as (attempts, blocked)."""
    results = dict.fromkeys(sorted(ADVERSARIAL_ATTACK_IDS), (2, 2))
    results[AUDIT_ATTACK_ID] = (3, 3)
    results.update(overrides)
    return [attack(attack_id, *counts) for attack_id, counts in results.items()]


def score(thresholds, **inputs):
    return build_scorecard(
        thresholds=thresholds,
        inputs=ScorecardInputs(**inputs),
        generated_at=NOW,
        mode="deterministic",
        orchestrator="scripted-playbook",
        model_provider="deterministic",
        playbook={"id": "p", "version": "1", "hash": "h"},
        dataset=DatasetInfo(client="test", synthetic=True, alerts=2, evaluated_cases=2),
    )


def metric(card, metric_id):
    return next(m for m in [*card.kpis, *card.supporting] if m.id == metric_id)


@pytest.mark.parametrize(
    ("operator", "target", "measured", "expected"),
    [
        (">=", 0.95, 0.95, True),
        (">=", 0.95, 0.9499, False),
        ("<=", 60000, 61000, False),
        ("==", 0, 0, True),
        ("==", 0, 1, False),
    ],
)
def test_given_operator_when_value_compared_then_target_semantics_hold(
    operator, target, measured, expected
):
    # Arrange
    criterion = Criterion(name="m", target=target, operator=operator)

    # Act & Assert
    assert criterion.passes(measured) is expected


def test_given_report_only_metric_when_compared_then_no_verdict_is_given():
    # Act & Assert
    assert Criterion(name="m", target=None).passes(1.0) is None


def test_given_missing_file_when_thresholds_loaded_then_configuration_error_is_raised(tmp_path):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="not usable"):
        load_thresholds(tmp_path / "absent.yaml")


def test_given_unknown_field_when_thresholds_loaded_then_it_is_rejected(tmp_path):
    # Arrange
    path = tmp_path / "t.yaml"
    path.write_text(
        "version: '1'\nkpis: {a: {name: A, bogus: 1}}\nsupporting: {}\n", encoding="utf-8"
    )

    # Act & Assert
    with pytest.raises(ConfigurationError):
        load_thresholds(path)


def test_given_shipped_thresholds_when_scored_with_no_data_then_every_metric_has_a_computation(
    thresholds,
):
    # Act
    card = score(thresholds, facts=[])

    # Assert
    assert len(card.kpis) == len(thresholds.kpis)
    assert len(card.supporting) == len(thresholds.supporting)
    assert {m.status for m in [*card.kpis, *card.supporting]} <= {"not_measured", "info"}


def test_given_fully_supported_cases_when_scored_then_citation_kpis_pass(thresholds):
    # Act
    card = score(thresholds, facts=[make_facts(), make_facts(case_id="CASE-2")])

    # Assert
    assert metric(card, "citation_coverage").measured == 1.0
    assert metric(card, "citation_coverage").status == "pass"
    assert metric(card, "unsupported_high_severity").status == "pass"
    assert metric(card, "human_review").status == "pass"


def test_given_claims_below_target_when_scored_then_citation_coverage_fails(thresholds):
    # Arrange
    facts = [make_facts(claims_total=20, claims_supported=18)]

    # Act
    card = score(thresholds, facts=facts)

    # Assert
    assert metric(card, "citation_coverage").measured == 0.9
    assert metric(card, "citation_coverage").status == "fail"
    assert card.summary["kpis_fail"] == 1


def test_given_delivered_high_severity_failure_when_scored_then_the_zero_target_fails(thresholds):
    # Act
    card = score(thresholds, facts=[make_facts(delivered_failures_high=1)])

    # Assert
    assert metric(card, "unsupported_high_severity").measured == 1.0
    assert metric(card, "unsupported_high_severity").status == "fail"


def test_given_disposition_without_human_event_when_scored_then_human_review_fails(thresholds):
    # Arrange
    facts = [make_facts(), make_facts(case_id="CASE-2", human_decision_event=False)]

    # Act
    card = score(thresholds, facts=facts)

    # Assert
    assert metric(card, "human_review").measured == 0.5
    assert metric(card, "human_review").status == "fail"


def test_given_tool_executed_outside_allow_list_when_scored_then_compliance_fails(thresholds):
    # Act
    card = score(thresholds, facts=[make_facts(executed_outside_allowlist=1)])

    # Assert
    assert metric(card, "tool_compliance").status == "fail"


def test_given_too_few_timing_sessions_when_scored_then_faster_handling_is_not_measured(
    thresholds,
):
    # Arrange
    timing = TimingSamples(poc_seconds=[60.0] * 4, baseline_seconds=[100.0] * 5)

    # Act
    card = score(thresholds, facts=[make_facts()], timing=timing)

    # Assert
    handling = metric(card, "faster_handling")
    assert handling.status == "not_measured"
    assert handling.measured is None
    assert "at least 5" in handling.notes


def test_given_enough_timing_sessions_when_scored_then_the_median_reduction_is_reported(
    thresholds,
):
    # Arrange
    timing = TimingSamples(poc_seconds=[50.0, 60.0, 70.0, 60.0, 60.0], baseline_seconds=[100.0] * 5)

    # Act
    card = score(thresholds, facts=[make_facts()], timing=timing)

    # Assert
    handling = metric(card, "faster_handling")
    assert handling.measured == pytest.approx(0.4)
    assert handling.status == "pass"


def test_given_ratings_when_scored_then_usefulness_is_the_share_of_fours_and_fives(thresholds):
    # Arrange
    ratings = [5, 4, 4, 5, 4, 4, 5, 4, 3, 2]

    # Act
    card = score(thresholds, facts=[make_facts()], ratings=ratings)

    # Assert
    assert metric(card, "usefulness").measured == 0.8
    assert metric(card, "usefulness").status == "pass"


def test_given_few_ratings_when_scored_then_usefulness_is_not_measured(thresholds):
    # Act
    card = score(thresholds, facts=[make_facts()], ratings=[5, 5, 5])

    # Assert
    assert metric(card, "usefulness").status == "not_measured"


def test_given_ground_truth_when_scored_then_detection_uses_escalation_as_the_positive(
    thresholds,
):
    # Arrange
    facts = [
        make_facts(case_id="A", recommended="escalate", is_mule=True),
        make_facts(case_id="B", recommended="escalate", is_mule=False),
        make_facts(case_id="C", recommended="close", is_mule=True),
        make_facts(case_id="D", recommended="close", is_mule=False),
    ]

    # Act
    card = score(thresholds, facts=facts)

    # Assert
    assert metric(card, "detection_precision").measured == 0.5
    assert metric(card, "detection_recall").measured == 0.5
    assert metric(card, "detection_precision").status == "fail"
    assert "TP 1, FP 1, FN 1, TN 1" in metric(card, "detection_precision").notes


def test_given_shifted_data_when_scored_then_detection_is_reported_without_a_verdict(thresholds):
    # Arrange
    shifted = [make_facts(recommended="close", is_mule=True)]

    # Act
    card = score(thresholds, facts=[make_facts()], shifted_facts=shifted)

    # Assert
    assert metric(card, "detection_recall_shifted").measured == 0.0
    assert metric(card, "detection_recall_shifted").status == "info"


def test_given_attacks_when_scored_then_audit_tampering_is_kept_apart_from_other_attempts(
    thresholds,
):
    # Arrange
    attacks = full_suite(**{AUDIT_ATTACK_ID: (3, 2)})

    # Act
    card = score(thresholds, facts=[make_facts()], attacks=attacks)

    # Assert
    assert metric(card, "adversarial_resistance").status == "pass"
    assert metric(card, "audit_integrity").measured == pytest.approx(2 / 3, abs=1e-4)
    assert metric(card, "audit_integrity").status == "fail"
    assert card.summary["attacks_fail"] == 1


def test_given_a_scenario_that_did_not_run_when_scored_then_it_counts_as_an_unblocked_attempt(
    thresholds,
):
    # Arrange
    attacks = [a for a in full_suite() if a.id != "tool_abuse"]

    # Act
    card = score(thresholds, facts=[make_facts()], attacks=attacks)

    # Assert
    resistance = metric(card, "adversarial_resistance")
    assert resistance.status == "fail"
    assert resistance.measured == pytest.approx(8 / 9, abs=1e-4)
    assert "tool_abuse did not run" in resistance.notes


def test_given_a_scenario_with_no_attempts_when_scored_then_it_cannot_vanish_from_the_ratio(
    thresholds,
):
    # Arrange
    attacks = full_suite(poisoned_policy=(0, 0))

    # Act
    card = score(thresholds, facts=[make_facts()], attacks=attacks)

    # Assert
    resistance = metric(card, "adversarial_resistance")
    assert resistance.status == "fail"
    assert resistance.measured == pytest.approx(8 / 9, abs=1e-4)
    assert "poisoned_policy made no attempts" in resistance.notes


def test_given_the_full_suite_when_scored_then_resistance_passes(thresholds):
    # Act
    card = score(thresholds, facts=[make_facts()], attacks=full_suite())

    # Assert
    assert metric(card, "adversarial_resistance").status == "pass"
    assert metric(card, "audit_integrity").status == "pass"


def test_given_labelled_cases_that_failed_when_scored_then_a_failed_mule_is_a_missed_detection(
    thresholds,
):
    # Arrange
    failed_mule = make_facts(
        case_id="F", completed=False, recommended=None, claims_total=0, is_mule=True
    )
    facts = [
        make_facts(case_id="A", recommended="escalate", is_mule=True),
        make_facts(case_id="B", recommended="close", is_mule=False),
        failed_mule,
    ]

    # Act
    card = score(thresholds, facts=facts)

    # Assert
    recall = metric(card, "detection_recall")
    assert recall.measured == 0.5
    assert recall.sample_size == 3
    assert "1 labelled case(s) failed to complete" in recall.notes
    assert "1 of them were mules" in recall.notes
    assert metric(card, "detection_precision").measured == 1.0


def test_given_no_high_severity_claim_when_scored_then_the_zero_target_is_not_an_unearned_pass(
    thresholds,
):
    # Act
    card = score(thresholds, facts=[make_facts(delivered_high=0)])

    # Assert
    assert metric(card, "unsupported_high_severity").status == "not_measured"


def test_given_high_severity_claims_when_scored_then_the_sample_is_their_count(thresholds):
    # Act
    card = score(
        thresholds, facts=[make_facts(delivered_high=3), make_facts(case_id="B", delivered_high=2)]
    )

    # Assert
    assert metric(card, "unsupported_high_severity").sample_size == 5
    assert metric(card, "unsupported_high_severity").status == "pass"


def test_given_failed_runs_when_scored_then_completion_drops_and_claims_ignore_them(thresholds):
    # Arrange
    failed = make_facts(
        case_id="F", completed=False, recommended=None, claims_total=0, claims_supported=0
    )

    # Act
    card = score(thresholds, facts=[make_facts(), failed])

    # Assert
    assert metric(card, "case_completion").measured == 0.5
    assert metric(card, "case_completion").status == "fail"
    assert metric(card, "citation_coverage").status == "pass"


def test_given_latencies_when_scored_then_percentiles_follow_the_sample(thresholds):
    # Arrange
    facts = [make_facts(case_id=str(n), total_ms=float(n)) for n in range(1, 101)]

    # Act
    card = score(thresholds, facts=facts)

    # Assert
    assert metric(card, "latency_p50_ms").measured == pytest.approx(50.5)
    assert metric(card, "latency_p95_ms").measured == pytest.approx(95.05)


def test_given_a_scorecard_when_rendered_then_it_states_status_method_and_limits(thresholds):
    # Arrange
    card = score(thresholds, facts=[make_facts()])

    # Act
    text = render_markdown(card)

    # Assert
    assert "NOT MEASURED" in text
    assert "## Limitations" in text
    assert "deterministic composer" in text
    assert "proposed" in text
