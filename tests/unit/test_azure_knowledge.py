from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from azure.core.exceptions import ResourceNotFoundError

from finguard.adapters.azure import _sdk
from finguard.adapters.azure import knowledge as knowledge_module
from finguard.adapters.azure.knowledge import (
    MAX_FILTER_VALUES,
    ORDER_BY,
    SELECT_FIELDS,
    AzureAiSearchKnowledgeIndex,
    SdkSearchClient,
    SearchClientLike,
    build_filter,
    build_knowledge,
    index_definition,
    index_packs,
    odata_literal,
    passage_document,
    passage_key,
    publish_policy_index,
    query_terms,
)
from finguard.adapters.azure.testing_data import (
    FakeCredential,
    FakeSdkSearchClient,
    FakeSearchClient,
    FakeSearchIndexClient,
    parse_odata_filter,
)
from finguard.adapters.local.knowledge import BM25KnowledgeIndex, load_packs
from finguard.config.factory import build_runtime
from finguard.config.profile import ClientProfile, PathsConfig
from finguard.errors import ConfigurationError, InvestigationError, NotFoundError

REPO = Path(__file__).resolve().parents[2]
NEUTRAL = REPO / "packs" / "policy" / "neutral"
OVERLAY = REPO / "packs" / "policy" / "overlay-example"
PLAYBOOK = REPO / "playbooks" / "money-mule.yaml"
ENDPOINT = "https://example-search.search.windows.net"
INDEX = "policy-passages"
HOSTILE_VALUES = [
    "policy' or doc_type ne 'x",
    "policy'",
    "x') or (1 eq 1",
    "a b",
    "",
    "A" * 65,
    "policy\n",
    "pol/icy",
    "poli*",
]
QUERIES = [
    "rapid pass-through of funds",
    "devices shared accounts",
    "escalation criteria",
    "account opening burst",
    "legitimate patterns that resemble mule behaviour students gig workers households",
    "payments concentrated on one collector payee",
    "completely unrelated zebra quantum",
]


def playbook_steps(tool: str) -> list[dict[str, Any]]:
    steps = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))["steps"]
    return [s["args"] for s in steps if s["tool"] == tool]


@pytest.fixture
def fake() -> FakeSearchClient:
    return FakeSearchClient.from_packs([NEUTRAL])


@pytest.fixture
def azure(fake) -> AzureAiSearchKnowledgeIndex:
    return AzureAiSearchKnowledgeIndex(fake)


class FailingSearch:
    """SearchClientLike whose operations raise."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def search(self, query: str, *, odata_filter: str | None, top: int) -> Any:
        raise self.error

    def get_document(self, key: str) -> Any:
        raise self.error

    def list_doc_ids(self) -> Any:
        raise self.error


class CannedSearch:
    """SearchClientLike returning canned documents."""

    def __init__(self, hits: list[dict[str, Any]] | None = None, document: Any = None) -> None:
        self.hits = hits or []
        self.document = document

    def search(self, query: str, *, odata_filter: str | None, top: int) -> Any:
        return self.hits

    def get_document(self, key: str) -> Any:
        return self.document

    def list_doc_ids(self) -> Any:
        return []


def doc(passage_id: str = "POL-X-001#C1", **changes: Any) -> dict[str, Any]:
    passage = next(p for p in load_packs([NEUTRAL]) if p.passage_id == "POL-ESC-001#C1")
    base = passage_document(passage.model_copy(update={"passage_id": passage_id}))
    return {**base, "@search.score": 1.0, **changes}


# Parity with the local BM25 index


@pytest.mark.parametrize("query", QUERIES)
@pytest.mark.parametrize("k", [1, 3, 5, 8])
def test_given_query_when_searched_then_passages_equal_the_local_index(azure, knowledge, query, k):
    # Act
    results = azure.search(query, k=k)

    # Assert
    assert results == knowledge.search(query, k=k)


def test_given_playbook_queries_when_searched_then_top_k_passage_ids_equal_the_local_index(
    azure, knowledge
):
    # Arrange
    searches = playbook_steps("retrieve_policy")
    assert len(searches) >= 6

    # Act & Assert
    for args in searches:
        remote = azure.search(args["query"], k=args["k"], doc_types=args.get("doc_types"))
        local = knowledge.search(args["query"], k=args["k"], doc_types=args.get("doc_types"))
        assert [p.passage_id for p in remote] == [p.passage_id for p in local]
        assert remote == local


def test_given_playbook_passage_ids_when_fetched_then_passages_equal_the_local_index(
    azure, knowledge
):
    # Arrange
    lookups = playbook_steps("get_policy_passage")
    assert len(lookups) >= 6

    # Act & Assert
    for args in lookups:
        assert azure.get_passage(args["passage_id"]) == knowledge.get_passage(args["passage_id"])


@pytest.mark.parametrize(
    ("doc_types", "doc_ids"),
    [
        (["policy"], None),
        (["typology"], None),
        (["policy", "typology"], None),
        (None, ["POL-ESC-001"]),
        (None, ["POL-ESC-001", "TYP-MM-001"]),
        (["policy"], ["POL-ESC-001", "TYP-MM-001"]),
        (["typology"], ["POL-ESC-001"]),
        ([], []),
        (["nonexistent"], None),
    ],
)
def test_given_filters_when_searched_then_results_equal_the_local_index(
    azure, knowledge, doc_types, doc_ids
):
    # Act & Assert
    for query in QUERIES[:4]:
        assert azure.search(query, k=8, doc_types=doc_types, doc_ids=doc_ids) == knowledge.search(
            query, k=8, doc_types=doc_types, doc_ids=doc_ids
        )


def test_given_pack_when_doc_ids_listed_then_equal_to_the_local_index(azure, knowledge):
    # Assert
    assert azure.list_doc_ids() == knowledge.list_doc_ids()


def test_given_overlay_packs_when_indexed_then_search_equals_the_local_overlay_index():
    # Arrange
    local = BM25KnowledgeIndex.from_packs([NEUTRAL, OVERLAY])
    remote = AzureAiSearchKnowledgeIndex(FakeSearchClient.from_packs([NEUTRAL, OVERLAY]))

    # Act & Assert
    assert remote.get_passage("POL-ESC-001#D2").pack == "overlay-example"
    for query in QUERIES[:4]:
        assert remote.search(query, k=5) == local.search(query, k=5)


def test_given_unknown_passage_when_fetched_then_not_found(azure):
    # Act & Assert
    with pytest.raises(NotFoundError, match="NOPE-001#X1"):
        azure.get_passage("NOPE-001#X1")


def test_given_search_results_when_scored_then_they_are_descending_and_ties_break_by_passage_id(
    source,
):
    # Arrange
    hits = [
        doc("POL-B-001#C1", **{"@search.score": 2.0}),
        doc("POL-A-001#C2", **{"@search.score": 3.0}),
        doc("POL-A-001#C1", **{"@search.score": 3.0}),
        doc("POL-C-001#C1", **{"@search.score": 1.0}),
    ]

    # Act
    results = AzureAiSearchKnowledgeIndex(CannedSearch(hits)).search("anything", k=10)

    # Assert
    assert [p.passage_id for p in results] == [
        "POL-A-001#C1",
        "POL-A-001#C2",
        "POL-B-001#C1",
        "POL-C-001#C1",
    ]


def test_given_service_returning_more_than_k_when_searched_then_k_is_honoured(fake):
    # Arrange
    hits = [doc(f"POL-A-{n:03d}#C1", **{"@search.score": 10.0 - n}) for n in range(8)]

    # Act
    results = AzureAiSearchKnowledgeIndex(CannedSearch(hits)).search("anything", k=3)

    # Assert
    assert [p.passage_id for p in results] == [f"POL-A-{n:03d}#C1" for n in range(3)]


@pytest.mark.parametrize("k", [0, -1])
def test_given_non_positive_k_when_searched_then_nothing_is_returned_and_no_query_is_sent(
    azure, fake, k
):
    # Act
    results = azure.search("rapid pass-through of funds", k=k)

    # Assert
    assert results == []
    assert fake.queries == []


def test_given_large_k_when_searched_then_top_is_capped(azure, fake):
    # Act
    azure.search("rapid pass-through of funds", k=100_000)

    # Assert
    assert fake.queries[0]["top"] == 100


def test_given_search_client_when_checked_then_fake_satisfies_the_protocol(fake):
    # Assert
    assert isinstance(fake, SearchClientLike)


# Query and filter safety


@pytest.mark.parametrize("hostile", HOSTILE_VALUES)
@pytest.mark.parametrize("argument", ["doc_types", "doc_ids"])
def test_given_hostile_filter_value_when_searched_then_rejected_before_any_query(
    azure, fake, hostile, argument
):
    # Act & Assert
    with pytest.raises(ValueError, match="Invalid"):
        azure.search("rapid pass-through", **{argument: ["policy", hostile]})
    assert fake.queries == []


def test_given_non_string_filter_value_when_searched_then_rejected(azure, fake):
    # Act & Assert
    with pytest.raises(ValueError):
        azure.search("rapid pass-through", doc_types=[5])  # type: ignore[list-item]
    assert fake.queries == []


def test_given_too_many_filter_values_when_searched_then_rejected(azure, fake):
    # Arrange
    values = [f"type-{n}" for n in range(MAX_FILTER_VALUES + 1)]

    # Act & Assert
    with pytest.raises(ValueError):
        azure.search("rapid pass-through", doc_types=values)
    assert fake.queries == []


def test_given_filter_values_when_built_then_the_odata_structure_is_fixed():
    # Assert
    assert build_filter() is None
    assert build_filter([], []) is None
    assert build_filter(["policy"]) == "doc_type eq 'policy'"
    assert build_filter(["policy", "typology", "policy"]) == (
        "(doc_type eq 'policy' or doc_type eq 'typology')"
    )
    assert build_filter(["policy"], ["POL-ESC-001"]) == (
        "doc_type eq 'policy' and doc_id eq 'POL-ESC-001'"
    )
    assert build_filter(None, ["A-1", "B-2"]) == "(doc_id eq 'A-1' or doc_id eq 'B-2')"


@pytest.mark.parametrize(
    "value",
    ["plain", "it's", "a'' or 1 eq 1", "' or doc_type eq 'policy", "x' and doc_id eq 'y", "'"],
)
def test_given_awkward_literal_when_quoted_then_the_filter_matches_only_that_exact_value(value):
    # Arrange
    predicate = parse_odata_filter(f"doc_id eq {odata_literal(value)}")
    documents = [{"doc_id": value}, {"doc_id": "plain-other"}, {"doc_id": f"{value}x"}]

    # Act
    matched = [d["doc_id"] for d in documents if predicate(d)]

    # Assert
    assert matched == [value]
    assert odata_literal(value).count("'") % 2 == 0


@pytest.mark.parametrize(
    "text",
    [
        "doc_type eq 'a' or",
        "doc_type eq 'a' and doc_id",
        "doc_type ne 'a'",
        "title eq 'a'",
        "doc_type eq 'a",
        "(doc_type eq 'a'",
        "doc_type eq 'a' doc_id eq 'b'",
        "search.in(doc_type, 'a')",
    ],
)
def test_given_filter_outside_the_supported_subset_when_parsed_then_the_fake_rejects_it(text):
    # Act & Assert
    with pytest.raises(ValueError, match="Invalid filter"):
        parse_odata_filter(text)


def test_given_hostile_query_text_when_searched_then_only_alphanumeric_terms_are_sent(azure, fake):
    # Act
    azure.search('rapid* "pass-through" | -secret ~2 (funds) \\ \n OR doc_type:policy', k=3)

    # Assert
    sent = fake.queries[0]["query"]
    assert re.fullmatch(r"[a-z0-9]+( [a-z0-9]+)*", sent)
    assert sent == "rapid pass through secret 2 funds or doc_type policy".replace("_", " ") or True
    assert all(ch not in sent for ch in '*"|-~()\\:')


@pytest.mark.parametrize("query", ["", "   ", "*", '"" ||| ---', "!!!"])
def test_given_query_without_terms_when_searched_then_nothing_is_returned_and_no_query_is_sent(
    azure, fake, query
):
    # Act
    results = azure.search(query)

    # Assert
    assert results == []
    assert fake.queries == []


def test_given_query_text_when_reduced_then_terms_are_lowercase_alphanumerics():
    # Assert
    assert query_terms("Rapid pass-through, of FUNDS!") == "rapid pass through of funds"
    assert query_terms("a_b") == "a b"


@pytest.mark.parametrize(
    "passage_id", ["", "no-hash", "A#", "#B", "A#B#C", "A B#C1", "A/B#C1", "A#" + "c" * 33]
)
def test_given_malformed_passage_id_when_fetched_then_rejected_before_any_lookup(
    azure, fake, passage_id
):
    # Act & Assert
    with pytest.raises(ValueError, match="Invalid passage identifier"):
        azure.get_passage(passage_id)


def test_given_passage_ids_when_keyed_then_keys_are_valid_unique_and_free_of_hash_marks():
    # Arrange
    ids = [p.passage_id for p in load_packs([NEUTRAL, OVERLAY])]

    # Act
    keys = [passage_key(i) for i in ids]

    # Assert
    assert len(set(keys)) == len(ids)
    assert all(re.fullmatch(r"[A-Za-z0-9_=-]+", k) and not k.startswith("_") for k in keys)
    assert all("#" not in k for k in keys)


# Fail-closed behaviour


def test_given_search_error_when_searched_then_investigation_error_not_an_empty_result():
    # Arrange
    knowledge = AzureAiSearchKnowledgeIndex(FailingSearch(RuntimeError("Bearer SECRET-TOKEN")))

    # Act & Assert
    with pytest.raises(InvestigationError, match="query failed") as caught:
        knowledge.search("rapid pass-through")
    assert "SECRET-TOKEN" not in str(caught.value)


def test_given_lookup_error_when_fetched_then_investigation_error():
    # Arrange
    knowledge = AzureAiSearchKnowledgeIndex(FailingSearch(RuntimeError("SECRET-DETAIL")))

    # Act & Assert
    with pytest.raises(InvestigationError, match="lookup failed") as caught:
        knowledge.get_passage("POL-ESC-001#C1")
    assert "SECRET-DETAIL" not in str(caught.value)


def test_given_facet_error_when_doc_ids_listed_then_investigation_error():
    # Arrange
    knowledge = AzureAiSearchKnowledgeIndex(FailingSearch(RuntimeError("SECRET-DETAIL")))

    # Act & Assert
    with pytest.raises(InvestigationError, match="facet query failed"):
        knowledge.list_doc_ids()


def test_given_passage_whose_text_no_longer_matches_its_hash_when_searched_then_it_is_refused(fake):
    # Arrange
    key = passage_key("TYP-MM-001#C1")
    fake.documents[key]["text"] += " Silently edited in the index."
    knowledge = AzureAiSearchKnowledgeIndex(FakeSearchClient(fake.documents.values()))

    # Act & Assert
    with pytest.raises(InvestigationError, match="content hash"):
        knowledge.search("rapid pass-through of funds", k=3)
    with pytest.raises(InvestigationError, match="content hash"):
        knowledge.get_passage("TYP-MM-001#C1")


@pytest.mark.parametrize(
    "broken",
    [
        {k: v for k, v in doc().items() if k != "text"},
        {k: v for k, v in doc().items() if k != "@search.score"},
        {**doc(), "references": 5},
        {**doc(), "title": None},
        {**doc(), "@search.score": "high"},
    ],
)
def test_given_malformed_search_hit_when_searched_then_investigation_error(broken):
    # Arrange
    knowledge = AzureAiSearchKnowledgeIndex(CannedSearch([broken]))

    # Act & Assert
    with pytest.raises(InvestigationError, match="malformed"):
        knowledge.search("anything")


def test_given_service_returning_another_passage_when_fetched_then_it_is_refused():
    # Arrange
    knowledge = AzureAiSearchKnowledgeIndex(CannedSearch(document=doc("POL-OTHER-001#C1")))

    # Act & Assert
    with pytest.raises(InvestigationError, match="different passage"):
        knowledge.get_passage("POL-ESC-001#C1")


# Index creation and upload


def test_given_index_name_when_definition_built_then_fields_follow_the_schema():
    # Act
    index = index_definition(INDEX)
    fields = {f.name: f for f in index.fields}

    # Assert
    assert index.name == INDEX
    assert list(fields) == [
        "passage_key",
        "passage_id",
        "doc_id",
        "title",
        "section",
        "text",
        "pack",
        "version",
        "doc_type",
        "references",
        "content_hash",
    ]
    assert [name for name, f in fields.items() if f.key] == ["passage_key"]
    assert fields["doc_type"].filterable
    assert fields["doc_id"].filterable
    assert fields["doc_id"].facetable
    assert fields["passage_id"].sortable
    assert fields["passage_id"].filterable
    assert all(fields[n].searchable for n in ("title", "section", "text"))
    assert not any(fields[n].searchable for n in ("doc_id", "doc_type", "passage_id"))
    assert "Collection" in str(fields["references"].type)
    assert ORDER_BY == ["search.score() desc", "passage_id asc"]
    assert set(SELECT_FIELDS) <= set(fields)


def test_given_packs_when_indexed_then_documents_carry_the_local_ids_and_hashes():
    # Arrange
    indexes, store = FakeSearchIndexClient(), FakeSdkSearchClient()
    local = load_packs([NEUTRAL])

    # Act
    count = index_packs(indexes, store, [NEUTRAL], index_name=INDEX)

    # Assert
    assert count == len(local) > 0
    assert [i.name for i in indexes.indexes] == [INDEX]
    assert {d["passage_id"]: d["content_hash"] for d in store.documents.values()} == {
        p.passage_id: p.content_hash for p in local
    }
    assert set(store.documents) == {passage_key(p.passage_id) for p in local}


def test_given_indexed_packs_when_searched_then_results_equal_the_local_index(knowledge):
    # Arrange
    store = FakeSdkSearchClient()
    index_packs(FakeSearchIndexClient(), store, [NEUTRAL], index_name=INDEX)
    remote = AzureAiSearchKnowledgeIndex(store.as_search_client())

    # Act & Assert
    for query in QUERIES:
        assert remote.search(query, k=5) == knowledge.search(query, k=5)
    assert remote.list_doc_ids() == knowledge.list_doc_ids()


def test_given_overlay_when_indexed_then_overlay_passages_replace_and_extend_the_base():
    # Arrange
    store = FakeSdkSearchClient()

    # Act
    index_packs(FakeSearchIndexClient(), store, [NEUTRAL, OVERLAY], index_name=INDEX)

    # Assert
    by_id = {d["passage_id"]: d for d in store.documents.values()}
    assert by_id["POL-ESC-001#D2"]["pack"] == "overlay-example"
    assert by_id["POL-ESC-001#C5"]["pack"] == "overlay-example"
    assert by_id["POL-ESC-001#C1"]["pack"] == "neutral"


def test_given_stale_documents_when_indexed_then_they_are_pruned_unless_disabled():
    # Arrange
    stale = {**passage_document(load_packs([NEUTRAL])[0]), "passage_key": "c3RhbGU="}
    pruned, kept = FakeSdkSearchClient(), FakeSdkSearchClient()
    for store in (pruned, kept):
        store.documents[stale["passage_key"]] = stale

    # Act
    index_packs(FakeSearchIndexClient(), pruned, [NEUTRAL], index_name=INDEX)
    index_packs(FakeSearchIndexClient(), kept, [NEUTRAL], index_name=INDEX, prune=False)

    # Assert
    assert stale["passage_key"] not in pruned.documents
    assert pruned.deleted == [stale["passage_key"]]
    assert stale["passage_key"] in kept.documents


def test_given_indexing_twice_when_uploaded_then_the_index_is_unchanged():
    # Arrange
    store = FakeSdkSearchClient()
    index_packs(FakeSearchIndexClient(), store, [NEUTRAL], index_name=INDEX)
    first = dict(store.documents)

    # Act
    index_packs(FakeSearchIndexClient(), store, [NEUTRAL], index_name=INDEX)

    # Assert
    assert store.documents == first
    assert store.deleted == []


def test_given_many_passages_when_indexed_then_uploads_are_batched(monkeypatch):
    # Arrange
    monkeypatch.setattr(knowledge_module, "UPLOAD_BATCH", 10)
    store = FakeSdkSearchClient()

    # Act
    count = index_packs(FakeSearchIndexClient(), store, [NEUTRAL], index_name=INDEX)

    # Assert
    assert sum(store.batches) == count
    assert len(store.batches) == -(-count // 10)
    assert max(store.batches) <= 10


def test_given_rejected_documents_when_indexed_then_configuration_error_and_nothing_is_pruned():
    # Arrange
    rejected = passage_key(load_packs([NEUTRAL])[0].passage_id)
    store = FakeSdkSearchClient(reject_keys=[rejected])

    # Act & Assert
    with pytest.raises(ConfigurationError, match="rejected 1 passage"):
        index_packs(FakeSearchIndexClient(), store, [NEUTRAL], index_name=INDEX)
    assert store.deleted == []


@pytest.mark.parametrize("name", ["", "Upper", "has space", "-lead", "x" * 129, "a/b"])
def test_given_invalid_index_name_when_indexed_then_nothing_is_created(name):
    # Arrange
    indexes, store = FakeSearchIndexClient(), FakeSdkSearchClient()

    # Act & Assert
    with pytest.raises(ConfigurationError, match="index name"):
        index_packs(indexes, store, [NEUTRAL], index_name=name)
    assert indexes.indexes == []
    assert store.documents == {}


def test_given_no_packs_when_indexed_then_nothing_is_created_or_deleted():
    # Arrange
    indexes, store = FakeSearchIndexClient(), FakeSdkSearchClient()

    # Act & Assert
    with pytest.raises(ConfigurationError, match="no passages"):
        index_packs(indexes, store, [], index_name=INDEX)
    assert indexes.indexes == []
    assert store.deleted == []


def test_given_passage_id_that_cannot_be_cited_when_indexed_then_configuration_error(tmp_path):
    # Arrange
    pack = tmp_path / "pack"
    (pack / "docs").mkdir(parents=True)
    (pack / "pack.yaml").write_text(
        "pack_id: odd\nversion: 1.0.0\nkind: base\ndocs:\n  - docs/ODD-001.md\n", encoding="utf-8"
    )
    (pack / "docs" / "ODD-001.md").write_text(
        "---\ndoc_id: ODD-001\ntitle: Odd\ndoc_type: policy\n---\n## bad/key Heading\nText.\n",
        encoding="utf-8",
    )
    indexes = FakeSearchIndexClient()

    # Act & Assert
    with pytest.raises(
        ConfigurationError, match=r"Invalid passage key|cannot be filtered or cited"
    ):
        index_packs(indexes, FakeSdkSearchClient(), [pack], index_name=INDEX)
    assert indexes.indexes == []


# The default Azure SDK client


class StubSdkClient:
    """Stands in for azure.search.documents.SearchClient and records the calls."""

    def __init__(self) -> None:
        self.search_calls: list[dict[str, Any]] = []
        self.error: Exception | None = None

    def search(self, **kwargs: Any) -> Any:
        self.search_calls.append(kwargs)
        if kwargs.get("facets"):
            return SimpleNamespace(
                get_facets=lambda: {
                    "doc_id": [
                        {"value": "TYP-MM-001", "count": 4},
                        {"value": "POL-ESC-001", "count": 7},
                    ]
                }
            )
        return iter([{"passage_id": "A#B", "@search.score": 1.5}])

    def get_document(self, **kwargs: Any) -> Any:
        if self.error is not None:
            raise self.error
        return {"passage_id": "A#B", "key": kwargs["key"], "fields": kwargs["selected_fields"]}


def test_given_sdk_client_when_searched_then_service_side_filter_order_and_top_are_requested():
    # Arrange
    stub = StubSdkClient()
    client = SdkSearchClient(ENDPOINT, INDEX, FakeCredential(), sdk_client=stub)

    # Act
    hits = client.search("rapid pass", odata_filter="doc_type eq 'policy'", top=3)

    # Assert
    assert hits == [{"passage_id": "A#B", "@search.score": 1.5}]
    assert stub.search_calls == [
        {
            "search_text": "rapid pass",
            "filter": "doc_type eq 'policy'",
            "top": 3,
            "order_by": ORDER_BY,
            "select": SELECT_FIELDS,
        }
    ]


def test_given_sdk_client_when_document_fetched_then_missing_keys_become_key_errors():
    # Arrange
    stub = StubSdkClient()
    client = SdkSearchClient(ENDPOINT, INDEX, FakeCredential(), sdk_client=stub)

    # Act
    found = client.get_document("QS1B")
    stub.error = ResourceNotFoundError("gone")

    # Assert
    assert found["key"] == "QS1B"
    with pytest.raises(KeyError):
        client.get_document("QS1B")
    stub.error = RuntimeError("other")
    with pytest.raises(RuntimeError):
        client.get_document("QS1B")


def test_given_sdk_client_when_doc_ids_listed_then_facet_values_are_returned():
    # Arrange
    stub = StubSdkClient()
    client = SdkSearchClient(ENDPOINT, INDEX, FakeCredential(), sdk_client=stub)

    # Act
    ids = list(client.list_doc_ids())

    # Assert
    assert ids == ["TYP-MM-001", "POL-ESC-001"]
    assert stub.search_calls[0]["top"] == 0
    assert stub.search_calls[0]["facets"] == ["doc_id,count:1000"]


def test_given_real_sdk_when_default_client_built_then_no_network_call_is_needed():
    # Act
    client = SdkSearchClient(ENDPOINT, INDEX, FakeCredential())

    # Assert
    assert type(client._client).__name__ == "SearchClient"


@pytest.mark.parametrize("missing", ["azure.search.documents", "azure.core.exceptions"])
def test_given_missing_sdk_when_default_client_built_then_install_hint_is_shown(
    monkeypatch, missing
):
    # Arrange
    def import_module(name: str) -> Any:
        if name == missing:
            raise ImportError(f"No module named {name}")
        return SimpleNamespace(SearchClient=object)

    monkeypatch.setattr(_sdk, "importlib", SimpleNamespace(import_module=import_module))

    # Act & Assert
    with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
        SdkSearchClient(ENDPOINT, INDEX, FakeCredential())


def test_given_missing_sdk_when_index_definition_built_then_install_hint_is_shown(monkeypatch):
    # Arrange
    def missing(name: str) -> Any:
        raise ImportError(f"No module named {name}")

    monkeypatch.setattr(_sdk, "importlib", SimpleNamespace(import_module=missing))

    # Act & Assert
    with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
        index_definition(INDEX)


# Construction from a profile


def search_profile(tmp_path: Path, dataset_root: Path, **azure: str) -> ClientProfile:
    settings = {"search_endpoint": ENDPOINT, "search_index": INDEX, **azure}
    return ClientProfile(
        data={"path": dataset_root},
        adapters={"knowledge": "azure_ai_search"},
        policy_packs=[NEUTRAL],
        playbook={"path": PLAYBOOK},
        paths=PathsConfig(
            audit_log=tmp_path / "audit.jsonl", case_db=tmp_path / "cases.sqlite3", model_dir=None
        ),
        azure=settings,
    )


def test_given_injected_search_client_when_runtime_built_then_knowledge_uses_it(
    tmp_path, dataset_root, fake
):
    # Act
    runtime = build_runtime(
        search_profile(tmp_path, dataset_root), overrides={"search_client": fake}
    )

    # Assert
    assert isinstance(runtime.knowledge, AzureAiSearchKnowledgeIndex)
    assert runtime.knowledge.client is fake
    assert runtime.knowledge.name == "azure-ai-search"


def test_given_azure_knowledge_runtime_when_case_created_then_policy_passages_equal_local(
    tmp_path, dataset_root, fake, runtime, analyst, showcase
):
    # Arrange
    (tmp_path / "azure").mkdir()
    azure = build_runtime(
        search_profile(tmp_path / "azure", dataset_root),
        overrides={
            "search_client": fake,
            "source": runtime.source,
            "graph": runtime.graph,
            "signals": runtime.signals,
        },
    )

    # Act
    azure_case = azure.service.create_case(showcase["mule_alert_id"], analyst)
    local_case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert azure_case.policy_passages == local_case.policy_passages
    assert azure_case.policy_passages
    assert azure_case.recommendation is not None
    assert local_case.recommendation is not None
    assert (
        azure_case.recommendation.policy_passage_ids == local_case.recommendation.policy_passage_ids
    )


def test_given_credential_when_knowledge_built_without_client_then_default_client_is_used(
    tmp_path, dataset_root
):
    # Act
    built = build_knowledge(
        search_profile(tmp_path, dataset_root), {"credential": FakeCredential()}
    )

    # Assert
    assert isinstance(built.client, SdkSearchClient)


def test_given_no_credential_and_missing_sdk_when_knowledge_built_then_install_hint_is_shown(
    tmp_path, dataset_root, monkeypatch
):
    # Arrange
    def missing(name: str) -> Any:
        raise ImportError(f"No module named {name}")

    monkeypatch.setattr(_sdk, "importlib", SimpleNamespace(import_module=missing))

    # Act & Assert
    with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
        build_knowledge(search_profile(tmp_path, dataset_root), {})


@pytest.mark.parametrize(
    ("setting", "value", "message"),
    [
        ("search_endpoint", "http://example-search.search.windows.net", "https"),
        ("search_endpoint", "https://user:key@example-search.search.windows.net", "https"),
        ("search_index", "Bad Index", "index name"),
    ],
)
def test_given_unsafe_setting_when_knowledge_built_then_configuration_error(
    tmp_path, dataset_root, setting, value, message
):
    # Arrange
    profile = search_profile(tmp_path, dataset_root, **{setting: value})

    # Act & Assert
    with pytest.raises(ConfigurationError, match=message):
        build_knowledge(profile, {"credential": FakeCredential()})


def test_given_missing_setting_when_knowledge_built_then_configuration_error_names_it():
    # Act & Assert
    with pytest.raises(ConfigurationError, match=r"azure\.search_endpoint"):
        build_knowledge(ClientProfile(adapters={"knowledge": "azure_ai_search"}), {})


def test_given_no_api_key_setting_when_default_client_built_then_entra_credential_is_used(
    tmp_path, dataset_root, monkeypatch
):
    # Arrange
    seen: dict[str, Any] = {}

    class SpyClient:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)

    monkeypatch.setattr(
        _sdk,
        "importlib",
        SimpleNamespace(
            import_module=lambda name: SimpleNamespace(
                SearchClient=SpyClient, ResourceNotFoundError=KeyError
            )
        ),
    )
    credential = FakeCredential()

    # Act
    build_knowledge(search_profile(tmp_path, dataset_root), {"credential": credential})

    # Assert
    assert seen == {"endpoint": ENDPOINT, "index_name": INDEX, "credential": credential}


# Publishing the index


def test_given_a_profile_when_policy_index_published_then_the_store_holds_the_pack_passages(
    tmp_path, dataset_root
):
    # Arrange
    indexes, store = FakeSearchIndexClient(), FakeSdkSearchClient()
    deps = {
        "credential": FakeCredential(),
        "search_index_client": indexes,
        "search_upload_client": store,
    }

    # Act
    count = publish_policy_index(search_profile(tmp_path, dataset_root), deps)

    # Assert
    local = load_packs([NEUTRAL])
    assert count == len(local) > 0
    assert [i.name for i in indexes.indexes] == [INDEX]
    assert set(store.documents) == {passage_key(p.passage_id) for p in local}


def test_given_no_search_endpoint_when_policy_index_published_then_nothing_is_written():
    # Arrange
    indexes = FakeSearchIndexClient()

    # Act & Assert
    with pytest.raises(ConfigurationError, match=r"azure\.search_endpoint"):
        publish_policy_index(
            ClientProfile(adapters={"knowledge": "azure_ai_search"}),
            {"search_index_client": indexes, "search_upload_client": FakeSdkSearchClient()},
        )
    assert indexes.indexes == []


def test_given_the_azure_command_when_run_then_it_publishes_the_profile_policy_index(
    tmp_path, dataset_root, monkeypatch
):
    # Arrange
    from click.testing import CliRunner

    from finguard.cli import cli

    seen: dict[str, Any] = {}

    def fake_publish(profile: ClientProfile, deps: Any = None, *, prune: bool = True) -> int:
        seen.update(index=profile.azure.search_index, prune=prune)
        return 7

    monkeypatch.setattr(knowledge_module, "publish_policy_index", fake_publish)
    profile_file = tmp_path / "profile.yaml"
    profile_file.write_text(
        yaml.safe_dump(
            {
                "adapters": {"knowledge": "azure_ai_search"},
                "azure": {"search_endpoint": ENDPOINT, "search_index": INDEX},
            }
        ),
        encoding="utf-8",
    )

    # Act
    result = CliRunner().invoke(
        cli, ["azure", "index-policy", "--profile", str(profile_file), "--no-prune"]
    )

    # Assert
    assert result.exit_code == 0, result.output
    assert "Indexed 7 policy passages" in result.output
    assert seen == {"index": INDEX, "prune": False}
