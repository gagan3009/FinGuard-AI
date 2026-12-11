from pathlib import Path

import pytest

from finguard.adapters.local.knowledge import BM25KnowledgeIndex, load_packs, parse_document
from finguard.errors import ConfigurationError

REPO = Path(__file__).resolve().parents[2]
NEUTRAL = REPO / "packs" / "policy" / "neutral"
OVERLAY = REPO / "packs" / "policy" / "overlay-example"


def test_given_policy_document_when_parsed_then_one_passage_per_section_with_stable_ids():
    # Act
    passages = parse_document(NEUTRAL / "docs" / "POL-ESC-001.md", "neutral", "1.0.0")

    # Assert
    assert [p.passage_id for p in passages] == [
        "POL-ESC-001#S1",
        "POL-ESC-001#C1",
        "POL-ESC-001#C2",
        "POL-ESC-001#C3",
        "POL-ESC-001#C4",
        "POL-ESC-001#D1",
        "POL-ESC-001#D2",
    ]


def test_given_same_document_when_parsed_twice_then_content_hashes_are_identical():
    # Act
    first = parse_document(NEUTRAL / "docs" / "TYP-MM-001.md", "neutral", "1.0.0")
    second = parse_document(NEUTRAL / "docs" / "TYP-MM-001.md", "neutral", "1.0.0")

    # Assert
    assert [p.content_hash for p in first] == [p.content_hash for p in second]


def test_given_overlay_when_loaded_after_base_then_it_replaces_and_adds_passages():
    # Act
    by_id = {p.passage_id: p for p in load_packs([NEUTRAL, OVERLAY])}

    # Assert
    assert by_id["POL-ESC-001#D2"].pack == "overlay-example"
    assert by_id["POL-ESC-001#C5"].pack == "overlay-example"
    assert by_id["POL-ESC-001#C1"].pack == "neutral"


def test_given_overlay_without_its_base_when_loaded_then_it_is_refused():
    # Act & Assert
    with pytest.raises(ConfigurationError, match="not loaded first"):
        load_packs([OVERLAY])


def test_given_overlay_loaded_before_base_when_loaded_then_it_is_refused():
    # Act & Assert
    with pytest.raises(ConfigurationError):
        load_packs([OVERLAY, NEUTRAL])


def write_document(tmp_path, *, doc_id="POL-X-001", doc_type="policy", version="1.0.0", key="C1"):
    path = tmp_path / "doc.md"
    path.write_text(
        f"---\ndoc_id: {doc_id}\ntitle: Example\ndoc_type: {doc_type}\nversion: '{version}'\n---\n\n"
        f"## {key} Heading\n\nSome guidance.\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("doc_id", "POL X 001"),
        ("doc_id", "x" * 41),
        ("doc_id", "POL-X-001;ignore"),
        ("doc_id", '"POL-X-001\\n"'),
        ("doc_type", "policy system"),
        ("version", "1.0 <b>"),
        ("key", "C1;drop"),
        ("key", "ABCDEFGHI"),
        ("key", "C1\\n"),
    ],
)
def test_given_a_malformed_identifier_when_a_document_is_parsed_then_it_is_refused(
    tmp_path, field, value
):
    # Arrange
    path = write_document(tmp_path, **{field: value})

    # Act & Assert
    with pytest.raises(ConfigurationError, match="Invalid"):
        parse_document(path, "neutral", "1.0.0")


def test_given_a_malformed_pack_id_when_a_document_is_parsed_then_it_is_refused(tmp_path):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="pack_id"):
        parse_document(write_document(tmp_path), "pack with spaces", "1.0.0")


def test_given_a_document_without_a_doc_id_when_parsed_then_it_is_refused(tmp_path):
    # Arrange
    path = tmp_path / "doc.md"
    path.write_text("---\ntitle: Example\n---\n\n## C1 Heading\n\ntext\n", encoding="utf-8")

    # Act & Assert
    with pytest.raises(ConfigurationError, match="doc_id"):
        parse_document(path, "neutral", "1.0.0")


def test_given_query_with_no_matching_terms_when_searched_then_nothing_is_returned():
    # Arrange
    index = BM25KnowledgeIndex.from_packs([NEUTRAL])

    # Act & Assert
    assert index.search("zzzzqqqq") == []


def test_given_doc_id_filter_when_searched_then_only_that_document_is_searched():
    # Arrange
    index = BM25KnowledgeIndex.from_packs([NEUTRAL])

    # Act
    results = index.search("rapid pass-through", k=8, doc_ids=["POL-ESC-001"])

    # Assert
    assert {p.doc_id for p in results} == {"POL-ESC-001"}
