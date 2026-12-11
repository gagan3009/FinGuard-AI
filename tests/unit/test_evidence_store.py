from datetime import UTC, datetime

import pytest

from finguard.domain.models import EvidenceKind
from finguard.errors import NotFoundError
from finguard.evidence.store import EvidenceDraft, EvidenceStore

T1 = datetime(2026, 3, 31, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 4, 1, 9, 30, tzinfo=UTC)


def draft(content: dict, kind: EvidenceKind = EvidenceKind.ALERT, refs=()) -> EvidenceDraft:
    return EvidenceDraft(
        kind=kind,
        title="title",
        summary="summary",
        source_system="test",
        content=content,
        refs=list(refs),
    )


def add(store: EvidenceStore, content: dict, at: datetime = T1, **kwargs):
    return store.add(draft(content, **kwargs), tool="t", tool_args={"a": 1}, retrieved_at=at)


def test_given_same_content_when_added_to_two_stores_then_evidence_ids_match():
    # Act
    first = add(EvidenceStore(), {"x": 1.5, "y": "z"})
    second = add(EvidenceStore(), {"y": "z", "x": 1.5})

    # Assert
    assert first.evidence_id == second.evidence_id


def test_given_different_content_when_added_then_evidence_ids_differ():
    # Arrange
    store = EvidenceStore()

    # Act
    first, second = add(store, {"x": 1}), add(store, {"x": 2})

    # Assert
    assert first.evidence_id != second.evidence_id


def test_given_different_retrieval_times_when_added_then_evidence_id_is_unchanged():
    # Act
    first = add(EvidenceStore(), {"x": 1}, at=T1)
    second = add(EvidenceStore(), {"x": 1}, at=T2)

    # Assert
    assert first.evidence_id == second.evidence_id


def test_given_duplicate_evidence_when_added_twice_then_store_keeps_one_item():
    # Arrange
    store = EvidenceStore()

    # Act
    add(store, {"x": 1})
    add(store, {"x": 1})

    # Assert
    assert len(store.items()) == 1


def test_given_reordered_items_when_bundle_hashed_then_hash_changes():
    # Arrange
    a, b = EvidenceStore(), EvidenceStore()
    add(a, {"x": 1})
    add(a, {"x": 2})
    add(b, {"x": 2})
    add(b, {"x": 1})

    # Act & Assert
    assert a.bundle_hash() != b.bundle_hash()


def test_given_reference_when_looked_up_then_owning_item_is_returned():
    # Arrange
    store = EvidenceStore()
    item = add(store, {"x": 1}, refs=["SIG-123"])

    # Act & Assert
    assert store.by_ref("SIG-123") == item


def test_given_unknown_evidence_id_when_fetched_then_not_found_is_raised():
    # Act & Assert
    with pytest.raises(NotFoundError):
        EvidenceStore().get("EV-0000000000")
