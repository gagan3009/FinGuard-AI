"""Evidence store. Evidence IDs derive from content hashes, so they are stable across runs."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from finguard.domain.canonical import sha256_hex, short_hash, to_jsonable
from finguard.domain.models import EvidenceItem, EvidenceKind, Scalar
from finguard.errors import NotFoundError


@dataclass
class EvidenceDraft:
    """Evidence produced by a tool before it receives an identifier."""

    kind: EvidenceKind
    title: str
    summary: str
    source_system: str
    content: dict[str, Any]
    refs: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


class EvidenceStore:
    """Collects the evidence items of one case in the order they were produced."""

    def __init__(self) -> None:
        self._items: dict[str, EvidenceItem] = {}

    def add(
        self,
        draft: EvidenceDraft,
        *,
        tool: str,
        tool_args: dict[str, Scalar],
        retrieved_at: datetime,
    ) -> EvidenceItem:
        content = to_jsonable(draft.content)
        identity = {"kind": draft.kind, "tool": tool, "args": tool_args, "content": content}
        evidence_id = f"EV-{short_hash(identity, 10).upper()}"
        existing = self._items.get(evidence_id)
        if existing is not None:
            return existing
        item = EvidenceItem(
            evidence_id=evidence_id,
            kind=draft.kind,
            title=draft.title,
            summary=draft.summary,
            source_system=draft.source_system,
            tool=tool,
            tool_args=tool_args,
            content=content,
            content_hash=sha256_hex(content),
            retrieved_at=retrieved_at,
            refs=list(draft.refs),
            flags=list(draft.flags),
        )
        self._items[evidence_id] = item
        return item

    def get(self, evidence_id: str) -> EvidenceItem:
        try:
            return self._items[evidence_id]
        except KeyError:
            raise NotFoundError(f"Unknown evidence: {evidence_id}") from None

    def __contains__(self, evidence_id: object) -> bool:
        return evidence_id in self._items

    def items(self) -> list[EvidenceItem]:
        return list(self._items.values())

    def by_kind(self, kind: EvidenceKind) -> list[EvidenceItem]:
        return [i for i in self._items.values() if i.kind == kind]

    def by_ref(self, ref: str) -> EvidenceItem | None:
        for item in self._items.values():
            if ref in item.refs:
                return item
        return None

    def bundle_hash(self) -> str:
        return bundle_hash(self._items.values())


def bundle_hash(items: Iterable[EvidenceItem]) -> str:
    """Hash of the ordered (evidence ID, content hash) pairs of a bundle."""
    return sha256_hex([(i.evidence_id, i.content_hash) for i in items])
