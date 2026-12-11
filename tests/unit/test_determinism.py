from datetime import UTC, datetime

from finguard.agent.composer import DeterministicModelProvider
from finguard.agent.playbook import load_playbook
from finguard.agent.runner import ScriptedPlaybookRunner
from finguard.agent.tools import ToolContext, ToolRegistry
from finguard.config.factory import build_runtime
from finguard.domain.models import Principal, PrincipalKind, Role


def claims_of(run):
    return [(c.claim_id, c.section, c.text, tuple(c.citations)) for c in run.draft.claims]


def test_given_same_alert_when_run_twice_then_evidence_and_claims_are_identical(
    run_factory, dataset
):
    # Arrange
    alert_id = dataset.showcase["mule_alert_id"]

    # Act
    _, first = run_factory(alert_id)
    _, second = run_factory(alert_id)

    # Assert
    assert [e.evidence_id for e in first.evidence] == [e.evidence_id for e in second.evidence]
    assert claims_of(first) == claims_of(second)


def test_given_different_clock_when_run_then_evidence_ids_do_not_change(
    source, signals, graph, knowledge, playbook_path, mule_run, dataset
):
    # Arrange
    registry = ToolRegistry(ToolContext(source, signals, graph, knowledge, source.as_of))
    playbook = load_playbook(playbook_path, known_tools=registry.names())
    later = datetime(2027, 1, 1, tzinfo=UTC)
    runner = ScriptedPlaybookRunner(
        playbook, registry, DeterministicModelProvider(), clock=lambda: later
    )
    alert = source.get_alert(dataset.showcase["mule_alert_id"])
    _, baseline = mule_run

    # Act
    rerun = runner.run(alert, _service(), "CASE-TEST")

    # Assert
    assert [e.evidence_id for e in rerun.evidence] == [e.evidence_id for e in baseline.evidence]
    assert rerun.evidence[0].retrieved_at != baseline.evidence[0].retrieved_at


def test_given_same_alert_when_investigated_in_two_runtimes_then_bundle_hash_matches(
    runtime, analyst, showcase, tmp_path, profile_factory, fixed_clock, shared_components
):
    # Arrange
    other = build_runtime(
        profile_factory(tmp_path / "other"), clock=fixed_clock, overrides=shared_components
    )

    # Act
    first = runtime.service.create_case(showcase["mule_alert_id"], analyst)
    second = other.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert first.evidence_bundle_hash == second.evidence_bundle_hash


def _service():
    return Principal(
        principal_id="agent-1", display_name="A", kind=PrincipalKind.SERVICE, roles=[Role.AGENT]
    )
