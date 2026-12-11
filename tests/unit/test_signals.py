import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from finguard.domain.models import (
    Channel,
    CounterpartyType,
    Direction,
    Severity,
    Transaction,
)
from finguard.signals import model as ml
from finguard.signals.features import compute_features, fifo_pass_through, weighted_median
from finguard.signals.rules import RuleThresholds, evaluate_rules, severity_for

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def txn(n: int, direction: Direction, amount: float, hours: float) -> Transaction:
    return Transaction(
        txn_id=f"SYN-TXN-{n:07d}",
        account_id="SYN-ACC-00001",
        direction=direction,
        amount=amount,
        ts=T0 + timedelta(hours=hours),
        channel=Channel.TRANSFER,
        counterparty_type=CounterpartyType.EXTERNAL,
        counterparty_id="EXT-X",
    )


def test_given_outflow_within_window_when_matched_then_full_pass_through():
    # Arrange
    txns = [txn(1, Direction.IN, 1000, 0), txn(2, Direction.OUT, 1000, 5)]

    # Act
    ratio, _, _ = fifo_pass_through(txns, timedelta(hours=24))

    # Assert
    assert ratio == pytest.approx(1.0)


def test_given_outflow_after_window_when_matched_then_no_pass_through():
    # Arrange
    txns = [txn(1, Direction.IN, 1000, 0), txn(2, Direction.OUT, 1000, 30)]

    # Act
    ratio, _, _ = fifo_pass_through(txns, timedelta(hours=24))

    # Assert
    assert ratio == 0.0


def test_given_partial_outflow_when_matched_then_ratio_is_the_matched_share():
    # Arrange
    txns = [txn(1, Direction.IN, 1000, 0), txn(2, Direction.OUT, 400, 2)]

    # Act
    ratio, dwell, _ = fifo_pass_through(txns, timedelta(hours=24))

    # Assert
    assert ratio == pytest.approx(0.4)
    assert dwell == [(2.0, 400.0)]


def test_given_two_inflows_when_one_outflow_spans_both_then_oldest_is_consumed_first():
    # Arrange
    txns = [
        txn(1, Direction.IN, 100, 0),
        txn(2, Direction.IN, 100, 1),
        txn(3, Direction.OUT, 150, 2),
    ]

    # Act
    _, dwell, _ = fifo_pass_through(txns, timedelta(hours=24))

    # Assert
    assert dwell == [(2.0, 100.0), (1.0, 50.0)]


def test_given_weighted_samples_when_median_taken_then_heavy_sample_dominates():
    # Assert
    assert weighted_median([(1.0, 1.0), (10.0, 100.0)]) == 10.0


def test_given_no_samples_when_median_taken_then_zero():
    # Assert
    assert weighted_median([]) == 0.0


@pytest.fixture
def mule_features(source, showcase):
    account_id = source.get_alert(showcase["mule_alert_id"]).account_id
    return compute_features(source, account_id, source.as_of)


@pytest.mark.parametrize(("ratio", "expected"), [(0.79, False), (0.80, True)])
def test_given_pass_through_at_threshold_when_rule_evaluated_then_boundary_is_inclusive(
    mule_features, ratio, expected
):
    # Arrange
    features = dataclasses.replace(mule_features, pass_through_24h=ratio)

    # Act
    result = next(r for r in evaluate_rules(features) if r.code == "RULE_RAPID_PASS_THROUGH")

    # Assert
    assert result.triggered is expected


def test_given_low_inflow_when_pass_through_is_high_then_rule_does_not_trigger(mule_features):
    # Arrange
    features = dataclasses.replace(mule_features, pass_through_24h=0.99, inflow_total=500.0)

    # Act
    result = next(r for r in evaluate_rules(features) if r.code == "RULE_RAPID_PASS_THROUGH")

    # Assert
    assert not result.triggered


def test_given_custom_thresholds_when_rule_evaluated_then_thresholds_are_honoured(mule_features):
    # Arrange
    strict = RuleThresholds(pass_through_ratio=0.999)

    # Act
    result = next(
        r for r in evaluate_rules(mule_features, strict) if r.code == "RULE_RAPID_PASS_THROUGH"
    )

    # Assert
    assert not result.triggered


@pytest.mark.parametrize(
    ("score", "triggered", "expected"),
    [
        (0.95, True, Severity.HIGH),
        (0.70, True, Severity.MEDIUM),
        (0.30, True, Severity.LOW),
        (0.95, False, Severity.INFO),
    ],
)
def test_given_score_and_trigger_state_when_severity_derived_then_band_is_correct(
    score, triggered, expected
):
    # Assert
    assert severity_for(score, triggered) == expected


def test_given_features_when_computed_then_pass_through_matches_rule_observation(
    source, mule_features
):
    # Act
    result = next(r for r in evaluate_rules(mule_features) if r.code == "RULE_RAPID_PASS_THROUGH")

    # Assert
    assert result.observations["pass_through_24h"] == mule_features.pass_through_24h


def test_given_trained_model_when_holdout_evaluated_then_it_separates_mules(trained_model):
    # Act
    metrics = trained_model.card["holdout_metrics"]

    # Assert
    assert metrics["roc_auc"] >= 0.95
    assert metrics["recall"] >= 0.8


def test_given_mule_account_when_model_scores_then_reason_codes_explain_the_score(
    trained_model, mule_features
):
    # Arrange
    scorer = ml.ModelScorer(trained_model)

    # Act
    result = scorer.result_for(mule_features)

    # Assert
    assert result.triggered
    assert result.reason_codes
    assert all(r.contribution and r.contribution > 0 for r in result.reason_codes)


def test_given_tampered_model_artifact_when_loaded_then_integrity_error_is_raised(
    model_dir, tmp_path
):
    # Arrange
    import shutil

    copy = tmp_path / "model"
    shutil.copytree(model_dir, copy)
    artifact = copy / "model.joblib"
    artifact.write_bytes(artifact.read_bytes() + b"tamper")

    # Act & Assert
    with pytest.raises(ml.ModelIntegrityError):
        ml.load_model(copy)


def test_given_saved_model_when_loaded_then_predictions_are_identical(
    trained_model, model_dir, mule_features
):
    # Act
    loaded = ml.load_model(model_dir)

    # Assert
    assert ml.ModelScorer(loaded).probability(mule_features) == pytest.approx(
        ml.ModelScorer(trained_model).probability(mule_features)
    )
