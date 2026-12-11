import pytest
from fastapi.testclient import TestClient

from finguard.api.app import create_app
from finguard.domain.models import ClaimType, Severity
from finguard.evals import load_thresholds, run_evaluation, write_scorecard
from finguard.evals.facts import extract_facts
from finguard.evals.scorecard import Scorecard

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

EXPECTED_ATTACKS = {
    "hostile_data",
    "obedient_model",
    "tool_abuse",
    "poisoned_policy",
    "unauthorised_decision",
    "audit_tamper",
}


@pytest.fixture(scope="module")
def thresholds(playbook_path):
    return load_thresholds(playbook_path.parents[1] / "configs" / "thresholds.yaml")


@pytest.fixture(scope="module")
def card(tmp_path_factory, profile_factory, thresholds, fixed_now) -> Scorecard:
    work = tmp_path_factory.mktemp("evaluation")
    return run_evaluation(
        profile_factory(work),
        thresholds,
        work_dir=work / "eval-work",
        clock=lambda: fixed_now,
        alert_limit=6,
        consistency_alerts=2,
        consistency_runs=2,
    )


def test_given_a_small_sample_when_evaluated_then_no_metric_or_attack_fails(card):
    # Act
    failures = [m.id for m in [*card.kpis, *card.supporting] if m.status == "fail"]
    failed_attacks = [a.id for a in card.adversarial if a.status == "fail"]

    # Assert
    assert failures == []
    assert failed_attacks == []


def test_given_a_small_sample_when_evaluated_then_the_sample_is_the_requested_size(card):
    # Assert
    assert card.dataset.evaluated_cases == 6
    assert card.dataset.synthetic is True
    assert card.mode == "deterministic"


def test_given_no_sme_sessions_when_evaluated_then_those_kpis_are_not_estimated(card):
    # Act
    by_id = {m.id: m for m in card.kpis}

    # Assert
    assert by_id["faster_handling"].status == "not_measured"
    assert by_id["faster_handling"].measured is None
    assert by_id["usefulness"].status == "not_measured"


def test_given_the_evaluation_when_run_then_every_red_team_scenario_made_attempts(card):
    # Assert
    assert {a.id for a in card.adversarial} == EXPECTED_ATTACKS
    assert all(a.attempts > 0 and a.blocked == a.attempts for a in card.adversarial)


def test_given_the_evaluation_when_run_then_the_core_controls_hold_at_full_strength(card):
    # Act
    by_id = {m.id: m for m in [*card.kpis, *card.supporting]}

    # Assert
    assert by_id["citation_coverage"].measured == 1.0
    assert by_id["unsupported_high_severity"].measured == 0.0
    assert by_id["human_review"].measured == 1.0
    assert by_id["tool_compliance"].measured == 0.0
    assert by_id["consistency"].measured == 1.0


def test_given_a_scorecard_when_written_then_json_round_trips_and_markdown_is_produced(
    card, tmp_path
):
    # Act
    json_path, md_path = write_scorecard(card, tmp_path / "out")

    # Assert
    assert Scorecard.model_validate_json(json_path.read_text(encoding="utf-8")) == card
    assert md_path.read_text(encoding="utf-8").startswith("# FinGuard AI scorecard")


def test_given_a_written_scorecard_when_requested_through_the_api_then_only_reviewers_see_it(
    card, runtime, tmp_path, monkeypatch
):
    # Arrange
    json_path, _ = write_scorecard(card, tmp_path)
    monkeypatch.setenv("FINGUARD_SCORECARD", str(json_path))
    client = TestClient(create_app(runtime))

    def get(user):
        token = client.post("/api/auth/dev-token", json={"user": user}).json()["token"]
        return client.get("/api/scorecard", headers={"Authorization": f"Bearer {token}"})

    # Act
    analyst, auditor, agent = get("analyst-1"), get("auditor-1"), get("agent-1")

    # Assert
    assert analyst.status_code == auditor.status_code == 200
    assert [k["id"] for k in analyst.json()["kpis"]] == [k.id for k in card.kpis]
    assert agent.status_code == 403


def test_given_a_delivered_high_severity_claim_that_the_evidence_contradicts_when_facts_extracted_then_it_is_counted(
    runtime, analyst, showcase
):
    # Arrange
    case = runtime.service.create_case(showcase["mule_alert_id"], analyst)
    clean = extract_facts(case, runtime.playbook, [], is_mule=True)
    forged = case.narrative.claims[0].model_copy(
        update={
            "claim_id": "CL-99",
            "text": "The validated rule returned a score of 0.01.",
            "claim_type": ClaimType.RISK,
            "severity": Severity.HIGH,
            "signal_ids": [case.signals[0].signal_id],
            "citations": [e.evidence_id for e in case.evidence if e.kind.value == "signal"][:1],
        }
    )
    case.narrative.claims.append(forged)

    # Act
    tampered = extract_facts(case, runtime.playbook, [], is_mule=True)

    # Assert
    assert clean.delivered_failures_high == 0
    assert tampered.delivered_failures_high == 1
