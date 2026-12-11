"""Approved playbooks: versioned, integrity-hashed definitions of the permitted steps."""

from __future__ import annotations

import re
from collections.abc import Collection
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from finguard.domain.canonical import sha256_hex
from finguard.domain.models import SectionSpec
from finguard.errors import PlaybookError

ALLOWED_VARIABLES = frozenset({"$alert_id", "$account_id"})
_INTEGRITY_LINE = re.compile(r"^integrity_sha256:.*$", re.MULTILINE)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Approval(_Strict):
    status: Literal["draft", "approved"]
    approved_by: str
    approved_at: str
    note: str = ""


class PlaybookStep(_Strict):
    id: str
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    required: bool = True
    description: str = ""


class Criterion(_Strict):
    id: str
    description: str
    passage_id: str
    when: dict[str, Any]


class DecisionRule(_Strict):
    escalate_if_met_at_least: int
    close_if_met_at_most: int
    passage_id: str


class Playbook(_Strict):
    id: str
    version: str
    typology: str
    title: str
    description: str
    approval: Approval
    allowed_tools: list[str]
    max_tool_calls: int = 30
    steps: list[PlaybookStep]
    sections: list[SectionSpec]
    criteria: list[Criterion]
    decision_rule: DecisionRule
    policy_map: dict[str, str] = Field(default_factory=dict)
    integrity_sha256: str = "UNSEALED"

    def content_hash(self) -> str:
        """Hash of the playbook content, excluding the integrity field itself."""
        return sha256_hex(self.model_dump(mode="json", exclude={"integrity_sha256"}))


def _validate(playbook: Playbook, known_tools: Collection[str]) -> None:
    unknown = sorted(set(playbook.allowed_tools) - set(known_tools))
    if unknown:
        raise PlaybookError(f"Playbook allows unknown tools: {', '.join(unknown)}")
    step_ids = [s.id for s in playbook.steps]
    if len(step_ids) != len(set(step_ids)):
        raise PlaybookError("Playbook step ids must be unique")
    if len(playbook.steps) > playbook.max_tool_calls:
        raise PlaybookError("Playbook has more steps than its tool-call budget")
    for step in playbook.steps:
        if step.tool not in playbook.allowed_tools:
            raise PlaybookError(f"Step {step.id} uses tool {step.tool} outside the allow-list")
        for value in step.args.values():
            if isinstance(value, str) and value.startswith("$") and value not in ALLOWED_VARIABLES:
                raise PlaybookError(f"Step {step.id} uses unknown variable {value}")


def load_playbook(
    path: Path,
    *,
    known_tools: Collection[str],
    require_approved: bool = True,
    verify_integrity: bool = True,
) -> Playbook:
    """Load and validate a playbook. Tampered or unapproved playbooks are refused."""
    try:
        playbook = Playbook.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError) as exc:
        raise PlaybookError(f"Invalid playbook {path.name}: {exc}") from exc
    _validate(playbook, known_tools)
    if verify_integrity and playbook.integrity_sha256 != playbook.content_hash():
        raise PlaybookError(f"Playbook {playbook.id} failed its integrity check")
    if require_approved and playbook.approval.status != "approved":
        raise PlaybookError(f"Playbook {playbook.id} is not approved")
    return playbook


def seal_playbook(path: Path) -> str:
    """Compute the integrity hash and write it into the playbook file. Returns the hash."""
    text = path.read_text(encoding="utf-8")
    playbook = Playbook.model_validate(yaml.safe_load(text))
    digest = playbook.content_hash()
    if not _INTEGRITY_LINE.search(text):
        raise PlaybookError("Playbook file has no integrity_sha256 line to seal")
    path.write_text(_INTEGRITY_LINE.sub(f"integrity_sha256: {digest}", text), encoding="utf-8")
    return digest
