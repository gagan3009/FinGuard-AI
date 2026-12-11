from pathlib import Path

import pytest

from finguard.agent.playbook import load_playbook
from finguard.config.factory import build_runtime
from finguard.config.profile import PathsConfig, load_profile
from finguard.domain.models import DispositionAction, EvidenceKind
from finguard.errors import AuthorizationError, PlaybookError

REPO = Path(__file__).resolve().parents[2]
PROFILE_PATH = REPO / "configs" / "client-b-structuring.yaml"
PLAYBOOK_PATH = REPO / "playbooks" / "structuring-review.yaml"
PACK = REPO / "packs" / "policy" / "structuring-stub"
SAMPLE_SIZE = 12

pytestmark = pytest.mark.e2e


@pytest.fixture
def client_b(tmp_path, shared_components, dataset_root, model_dir, fixed_clock):
    shipped = load_profile(PROFILE_PATH)
    profile = shipped.model_copy(
        update={
            "data": shipped.data.model_copy(update={"path": dataset_root}),
            "playbook": shipped.playbook.model_copy(update={"path": PLAYBOOK_PATH}),
            "policy_packs": [PACK],
            "paths": PathsConfig(
                audit_log=tmp_path / "audit.jsonl",
                case_db=tmp_path / "cases.sqlite3",
                model_dir=model_dir,
            ),
        }
    )
    reusable = {k: v for k, v in shared_components.items() if k != "knowledge"}
    return build_runtime(profile, clock=fixed_clock, overrides=reusable)


@pytest.fixture
def sample_cases(client_b, agent, showcase):
    ids = [a.alert_id for a in client_b.source.list_alerts()]
    chosen = [*showcase.values(), *[i for i in ids if i not in showcase.values()]][:SAMPLE_SIZE]
    return [client_b.service.create_case(alert_id, agent) for alert_id in chosen]


def test_given_the_shipped_second_profile_when_loaded_then_it_validates_without_core_changes():
    # Act
    profile = load_profile(PROFILE_PATH)

    # Assert
    assert profile.client == "client-b"
    assert profile.playbook.path.name == "structuring-review.yaml"
    assert profile.policy_packs == [Path("packs/policy/structuring-stub")]


def test_given_a_second_typology_when_alerts_are_investigated_then_every_case_is_fully_supported(
    sample_cases,
):
    # Assert
    assert len(sample_cases) == SAMPLE_SIZE
    for case in sample_cases:
        assert case.status.value == "pending_review"
        assert case.playbook_id == "structuring-review"
        assert case.narrative.report.removed_claims == 0
        assert case.narrative.report.citation_coverage == 1.0
        assert case.narrative.report.missing_sections == []


def test_given_a_second_typology_when_investigated_then_only_its_narrower_allow_list_is_used(
    client_b, sample_cases
):
    # Act
    used = {r.tool for case in sample_cases for r in case.run_trace}
    kinds = {e.kind for case in sample_cases for e in case.evidence}

    # Assert
    assert used <= set(client_b.playbook.allowed_tools)
    assert "get_graph_neighborhood" not in used
    assert EvidenceKind.GRAPH not in kinds


def test_given_a_second_typology_when_recommended_then_it_cites_only_its_own_policy(sample_cases):
    # Act
    passage_ids = {p for case in sample_cases for p in case.recommendation.policy_passage_ids}
    criteria = {c.criterion_id for case in sample_cases for c in case.recommendation.criteria}

    # Assert
    assert passage_ids
    assert all(p.startswith("POL-ESC-002#") for p in passage_ids)
    assert criteria == {"C1", "C2", "C3"}


def test_given_a_second_typology_when_cases_are_decided_then_the_same_human_gate_applies(
    client_b, sample_cases, analyst, agent
):
    # Arrange
    case = sample_cases[0]

    # Act & Assert
    with pytest.raises(AuthorizationError, match="human"):
        client_b.service.decide(
            case.case_id, agent, DispositionAction.CLOSE, "Agent must not decide."
        )
    decision = client_b.service.decide(
        case.case_id, analyst, DispositionAction.CLOSE, "Reviewed in full."
    )
    assert decision.decided_by == analyst.principal_id


def test_given_a_tampered_second_playbook_when_loaded_then_it_is_refused(client_b, tmp_path):
    # Arrange
    tampered = tmp_path / "structuring-review.yaml"
    tampered.write_text(
        PLAYBOOK_PATH.read_text(encoding="utf-8").replace(
            "max_tool_calls: 20", "max_tool_calls: 40"
        ),
        encoding="utf-8",
    )

    # Act & Assert
    with pytest.raises(PlaybookError, match="integrity"):
        load_playbook(tampered, known_tools=client_b.registry.names())
