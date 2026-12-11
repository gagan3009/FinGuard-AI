import pytest

from finguard.agent.recommend import evaluate_criteria
from finguard.domain.models import GraphFindingKind, RecommendedAction
from finguard.evidence.store import EvidenceStore

SIGNAL_TOOL = "run_signal_checks"
SHARED_TOOL = "get_shared_attributes"
COMMUNITY_TOOL = "get_community_metrics"
ALL_TOOLS = frozenset({SIGNAL_TOOL, SHARED_TOOL, COMMUNITY_TOOL})


def evaluate(playbook, run, *, tools=ALL_TOOLS, signals=None, findings=None, subject=None):
    own = run.signals[0].subject_id if subject is None else subject
    recommendation, _ = evaluate_criteria(
        playbook,
        run.signals if signals is None else signals,
        run.graph_findings if findings is None else findings,
        EvidenceStore(),
        subject_id=own,
        called_tools=tools,
    )
    return recommendation


def benign_signals(run):
    """The run's signals with every indicator quiet."""
    return [s.model_copy(update={"triggered": False, "score": 0.05}) for s in run.signals]


def test_given_a_complete_mule_run_when_evaluated_then_it_escalates_with_high_confidence(
    playbook, mule_run
):
    # Act
    recommendation = evaluate(playbook, mule_run[1])

    # Assert
    assert recommendation.action == RecommendedAction.ESCALATE
    assert recommendation.confidence == "high"
    assert recommendation.criteria_unevaluated == 0
    assert all(c.evaluated for c in recommendation.criteria)


def test_given_no_tool_ran_when_evaluated_then_the_outcome_is_insufficient_evidence_not_closure(
    playbook, mule_run
):
    # Act
    recommendation = evaluate(playbook, mule_run[1], tools=frozenset(), signals=[], findings=[])

    # Assert
    assert recommendation.action == RecommendedAction.INSUFFICIENT_EVIDENCE
    assert recommendation.confidence == "low"
    assert recommendation.criteria_met == 0
    assert recommendation.criteria_unevaluated == recommendation.criteria_total == 4
    assert [c.evaluated for c in recommendation.criteria] == [False] * 4
    assert "could not be evaluated" in recommendation.rationale


def test_given_a_tool_ran_but_returned_no_signal_when_evaluated_then_the_criterion_is_unknown(
    playbook, mule_run
):
    # Act
    recommendation = evaluate(playbook, mule_run[1], signals=[])

    # Assert
    unknown = {c.criterion_id for c in recommendation.criteria if not c.evaluated}
    assert unknown == {"C1", "C2"}


def test_given_graph_tools_did_not_run_when_the_signals_are_quiet_then_closure_is_not_recommended(
    playbook, mule_run
):
    # Arrange
    run = mule_run[1]

    # Act
    recommendation = evaluate(
        playbook, run, tools=frozenset({SIGNAL_TOOL}), signals=benign_signals(run), findings=[]
    )

    # Assert
    assert recommendation.action == RecommendedAction.INSUFFICIENT_EVIDENCE
    assert recommendation.criteria_met == 0
    assert recommendation.criteria_unevaluated == 2


def test_given_an_unknown_criterion_that_cannot_change_the_outcome_when_evaluated_then_closure_stands(
    playbook, mule_run
):
    # Arrange
    run = mule_run[1]
    no_community = [f for f in run.graph_findings if f.kind != GraphFindingKind.COMMUNITY]

    # Act
    recommendation = evaluate(
        playbook,
        run,
        tools=frozenset({SIGNAL_TOOL, SHARED_TOOL}),
        signals=benign_signals(run),
        findings=[f for f in no_community if f.kind != GraphFindingKind.SHARED_DEVICE],
    )

    # Assert
    assert recommendation.action == RecommendedAction.CLOSE
    assert recommendation.confidence == "medium"
    assert (recommendation.criteria_met, recommendation.criteria_unevaluated) == (0, 1)


def test_given_enough_criteria_met_when_one_is_unknown_then_it_still_escalates_with_medium_confidence(
    playbook, mule_run
):
    # Arrange
    run = mule_run[1]
    no_community = [f for f in run.graph_findings if f.kind != GraphFindingKind.COMMUNITY]

    # Act
    recommendation = evaluate(
        playbook, run, tools=frozenset({SIGNAL_TOOL, SHARED_TOOL}), findings=no_community
    )

    # Assert
    assert recommendation.action == RecommendedAction.ESCALATE
    assert recommendation.confidence == "medium"
    assert recommendation.criteria_unevaluated == 1


def test_given_signals_and_findings_about_another_account_when_evaluated_then_they_are_ignored(
    playbook, mule_run
):
    # Act
    recommendation = evaluate(playbook, mule_run[1], subject="SYN-ACC-99999")

    # Assert
    assert recommendation.action == RecommendedAction.INSUFFICIENT_EVIDENCE
    assert recommendation.criteria_met == 0
    assert recommendation.criteria_unevaluated >= 3


@pytest.mark.parametrize("run_fixture", ["mule_run", "benign_run"])
def test_given_a_complete_run_when_the_engine_is_applied_again_then_the_run_outcome_is_reproduced(
    request, playbook, run_fixture
):
    # Arrange
    run = request.getfixturevalue(run_fixture)[1]

    # Act
    recommendation = evaluate(playbook, run)

    # Assert
    def outcome(r):
        return (
            r.action,
            r.confidence,
            [(c.criterion_id, c.met, c.evaluated) for c in r.criteria],
            r.rationale,
        )

    assert outcome(recommendation) == outcome(run.recommendation)
