import re
import shutil
from pathlib import Path

import pytest

from finguard.agent.playbook import load_playbook, seal_playbook
from finguard.agent.tools import DEFAULT_TOOLS
from finguard.errors import PlaybookError

TOOLS = {t.name for t in DEFAULT_TOOLS}


@pytest.fixture
def playbook_copy(playbook_path: Path, tmp_path: Path) -> Path:
    copy = tmp_path / "playbook.yaml"
    shutil.copy(playbook_path, copy)
    return copy


def rewrite(path: Path, old: str, new: str, count: int = 1) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, count), encoding="utf-8")


def test_given_sealed_playbook_when_loaded_then_it_validates(playbook_copy):
    # Act
    playbook = load_playbook(playbook_copy, known_tools=TOOLS)

    # Assert
    assert playbook.id == "money-mule-investigation"


def test_given_tampered_playbook_when_loaded_then_integrity_check_fails(playbook_copy):
    # Arrange
    rewrite(playbook_copy, "max_tool_calls: 32", "max_tool_calls: 33")

    # Act & Assert
    with pytest.raises(PlaybookError, match="integrity"):
        load_playbook(playbook_copy, known_tools=TOOLS)


def test_given_unknown_tool_in_allow_list_when_loaded_then_playbook_is_rejected(playbook_copy):
    # Arrange
    rewrite(playbook_copy, "allowed_tools:\n", "allowed_tools:\n  - delete_case\n")

    # Act & Assert
    with pytest.raises(PlaybookError, match="unknown tools"):
        load_playbook(playbook_copy, known_tools=TOOLS)


def test_given_step_tool_outside_allow_list_when_loaded_then_playbook_is_rejected(playbook_copy):
    # Arrange
    rewrite(playbook_copy, "  - get_policy_passage\nmax_tool_calls", "max_tool_calls")

    # Act & Assert
    with pytest.raises(PlaybookError, match="outside the allow-list"):
        load_playbook(playbook_copy, known_tools=TOOLS, verify_integrity=False)


def test_given_unknown_variable_in_step_args_when_loaded_then_playbook_is_rejected(playbook_copy):
    # Arrange
    rewrite(playbook_copy, "args: { account_id: $account_id }", "args: { account_id: $secret }")

    # Act & Assert
    with pytest.raises(PlaybookError, match="unknown variable"):
        load_playbook(playbook_copy, known_tools=TOOLS, verify_integrity=False)


def test_given_unapproved_playbook_when_loaded_then_it_is_refused(playbook_copy):
    # Arrange
    rewrite(playbook_copy, "status: approved", "status: draft")

    # Act & Assert
    with pytest.raises(PlaybookError, match="not approved"):
        load_playbook(playbook_copy, known_tools=TOOLS, verify_integrity=False)


def test_given_unapproved_playbook_when_approval_not_required_then_it_loads(playbook_copy):
    # Arrange
    rewrite(playbook_copy, "status: approved", "status: draft")

    # Act
    playbook = load_playbook(
        playbook_copy, known_tools=TOOLS, require_approved=False, verify_integrity=False
    )

    # Assert
    assert playbook.approval.status == "draft"


def test_given_steps_beyond_budget_when_loaded_then_playbook_is_rejected(playbook_copy):
    # Arrange
    rewrite(playbook_copy, "max_tool_calls: 32", "max_tool_calls: 3")

    # Act & Assert
    with pytest.raises(PlaybookError, match="budget"):
        load_playbook(playbook_copy, known_tools=TOOLS, verify_integrity=False)


def test_given_edited_playbook_when_resealed_then_it_loads_again(playbook_copy):
    # Arrange
    rewrite(playbook_copy, "max_tool_calls: 32", "max_tool_calls: 33")

    # Act
    digest = seal_playbook(playbook_copy)
    playbook = load_playbook(playbook_copy, known_tools=TOOLS)

    # Assert
    assert playbook.integrity_sha256 == digest
    assert re.fullmatch(r"[0-9a-f]{64}", digest)


def test_given_criteria_when_inspected_then_every_cited_passage_exists_in_the_policy_pack(
    playbook_copy, knowledge
):
    # Arrange
    playbook = load_playbook(playbook_copy, known_tools=TOOLS)
    cited = {c.passage_id for c in playbook.criteria} | {playbook.decision_rule.passage_id}
    cited |= set(playbook.policy_map.values())

    # Act
    missing = []
    for passage_id in cited:
        try:
            knowledge.get_passage(passage_id)
        except Exception:
            missing.append(passage_id)

    # Assert
    assert missing == []
