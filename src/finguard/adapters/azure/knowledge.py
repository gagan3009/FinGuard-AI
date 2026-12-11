"""KnowledgeIndex over Azure AI Search.

Written and tested against fakes; not validated against live Azure services.

Passages keep the identifiers and content hashes of the local index. Azure AI Search keys may
only contain letters, digits, dashes, underscores and equal signs, so the index key
(passage_key) is the URL-safe Base64 encoding of the passage ID and the citable ID itself is
stored in the passage_id field.

search() sends a text query reduced to alphanumeric terms, so query operators cannot be
injected, and an OData filter built only from values that match a strict identifier pattern.
Invalid values are rejected before any request is made. Every returned passage is checked
against its content hash. A service failure raises InvestigationError; it never returns an
empty result that could be mistaken for "no policy applies".
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

from pydantic import ValidationError

from finguard.adapters.azure._sdk import credential, require, setting
from finguard.adapters.local.knowledge import load_packs
from finguard.config.profile import ClientProfile
from finguard.domain.canonical import sha256_hex
from finguard.domain.models import PolicyPassage
from finguard.errors import ConfigurationError, InvestigationError, NotFoundError

SELECT_FIELDS = [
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
ORDER_BY = ["search.score() desc", "passage_id asc"]
MAX_TOP = 100
MAX_FILTER_VALUES = 50
MAX_FACET_VALUES = 1000
UPLOAD_BATCH = 500

# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:-]{1,64}\Z")
PASSAGE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}#[A-Za-z0-9_.:-]{1,32}\Z")
_INDEX_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,127}\Z")
_TERM = re.compile(r"[A-Za-z0-9]+")


@runtime_checkable
class SearchClientLike(Protocol):
    """The three operations the adapter needs from Azure AI Search.

    search returns at most top documents ordered by score descending, then passage_id ascending;
    each carries its score as "@search.score". get_document raises KeyError for an unknown key.
    """

    def search(
        self, query: str, *, odata_filter: str | None, top: int
    ) -> Iterable[Mapping[str, Any]]: ...

    def get_document(self, key: str) -> Mapping[str, Any]: ...

    def list_doc_ids(self) -> Iterable[str]: ...


def passage_key(passage_id: str) -> str:
    """The key-safe index key for a passage ID."""
    return base64.urlsafe_b64encode(passage_id.encode("utf-8")).decode("ascii")


def odata_literal(value: str) -> str:
    """A quoted OData string literal. Embedded single quotes are doubled."""
    return "'" + value.replace("'", "''") + "'"


def _checked(values: Sequence[str], what: str) -> list[str]:
    unique = list(dict.fromkeys(values))
    if len(unique) > MAX_FILTER_VALUES or not all(
        isinstance(v, str) and IDENTIFIER.match(v) for v in unique
    ):
        raise ValueError(f"Invalid {what} filter")
    return unique


def _any_of(field: str, values: list[str]) -> str:
    clauses = [f"{field} eq {odata_literal(v)}" for v in values]
    return clauses[0] if len(clauses) == 1 else "(" + " or ".join(clauses) + ")"


def build_filter(
    doc_types: Sequence[str] | None = None, doc_ids: Sequence[str] | None = None
) -> str | None:
    """The OData filter for the given values, or None when no filter applies.

    Raises ValueError when a value is not a plain identifier, so no value can change the
    structure of the filter. An empty sequence means no restriction, as in the local index.
    """
    parts = []
    if doc_types:
        parts.append(_any_of("doc_type", _checked(doc_types, "doc_types")))
    if doc_ids:
        parts.append(_any_of("doc_id", _checked(doc_ids, "doc_ids")))
    return " and ".join(parts) or None


def query_terms(query: str) -> str:
    """The query reduced to lowercase alphanumeric terms (no operators, quotes or wildcards)."""
    return " ".join(term.lower() for term in _TERM.findall(query))


def passage_document(passage: PolicyPassage) -> dict[str, Any]:
    """The index document for a passage."""
    return {
        "passage_key": passage_key(passage.passage_id),
        "passage_id": passage.passage_id,
        "doc_id": passage.doc_id,
        "title": passage.title,
        "section": passage.section,
        "text": passage.text,
        "pack": passage.pack,
        "version": passage.version,
        "doc_type": passage.doc_type,
        "references": list(passage.references),
        "content_hash": passage.content_hash,
    }


def _to_passage(doc: Mapping[str, Any], *, scored: bool) -> PolicyPassage:
    try:
        passage = PolicyPassage(
            passage_id=doc["passage_id"],
            doc_id=doc["doc_id"],
            title=doc["title"],
            section=doc["section"],
            text=doc["text"],
            pack=doc["pack"],
            version=doc["version"],
            doc_type=doc["doc_type"],
            references=list(doc.get("references") or []),
            content_hash=doc["content_hash"],
            score=round(float(doc["@search.score"]), 4) if scored else None,
        )
    except (KeyError, TypeError, ValueError, ValidationError):
        raise InvestigationError("Azure AI Search returned a malformed policy passage") from None
    if sha256_hex(passage.text) != passage.content_hash:
        raise InvestigationError(
            f"The policy passage {passage.passage_id} failed its content hash check"
        )
    return passage


class AzureAiSearchKnowledgeIndex:
    """KnowledgeIndex whose passages live in an Azure AI Search index."""

    name = "azure-ai-search"

    def __init__(self, client: SearchClientLike) -> None:
        self.client = client

    def search(
        self,
        query: str,
        *,
        k: int = 5,
        doc_types: Sequence[str] | None = None,
        doc_ids: Sequence[str] | None = None,
    ) -> list[PolicyPassage]:
        odata_filter = build_filter(doc_types, doc_ids)
        terms = query_terms(query)
        if k <= 0 or not terms:
            return []
        try:
            hits = list(self.client.search(terms, odata_filter=odata_filter, top=min(k, MAX_TOP)))
        except Exception as exc:
            raise InvestigationError(
                f"The Azure AI Search query failed ({type(exc).__name__})"
            ) from None
        passages = [_to_passage(hit, scored=True) for hit in hits]
        passages.sort(key=lambda p: (-(p.score or 0.0), p.passage_id))
        return passages[:k]

    def get_passage(self, passage_id: str) -> PolicyPassage:
        if not isinstance(passage_id, str) or not PASSAGE_ID.match(passage_id):
            raise ValueError("Invalid passage identifier")
        try:
            doc = self.client.get_document(passage_key(passage_id))
        except KeyError:
            raise NotFoundError(f"Unknown policy passage: {passage_id}") from None
        except Exception as exc:
            raise InvestigationError(
                f"The Azure AI Search lookup failed ({type(exc).__name__})"
            ) from None
        passage = _to_passage(doc, scored=False)
        if passage.passage_id != passage_id:
            raise InvestigationError("Azure AI Search returned a different passage than requested")
        return passage

    def list_doc_ids(self) -> list[str]:
        try:
            return sorted({str(doc_id) for doc_id in self.client.list_doc_ids()})
        except Exception as exc:
            raise InvestigationError(
                f"The Azure AI Search facet query failed ({type(exc).__name__})"
            ) from None


class SdkSearchClient:
    """SearchClientLike over azure.search.documents.SearchClient with an Entra credential."""

    def __init__(
        self, endpoint: str, index_name: str, token_credential: Any, *, sdk_client: Any = None
    ) -> None:
        self._errors = require("azure.core.exceptions")
        self._client = sdk_client or require("azure.search.documents").SearchClient(
            endpoint=endpoint, index_name=index_name, credential=token_credential
        )

    def search(
        self, query: str, *, odata_filter: str | None, top: int
    ) -> Iterable[Mapping[str, Any]]:
        return list(
            self._client.search(
                search_text=query,
                filter=odata_filter,
                top=top,
                order_by=ORDER_BY,
                select=SELECT_FIELDS,
            )
        )

    def get_document(self, key: str) -> Mapping[str, Any]:
        try:
            return self._client.get_document(key=key, selected_fields=SELECT_FIELDS)
        except self._errors.ResourceNotFoundError:
            raise KeyError(key) from None

    def list_doc_ids(self) -> Iterable[str]:
        results = self._client.search(
            search_text="*", facets=[f"doc_id,count:{MAX_FACET_VALUES}"], top=0
        )
        return [facet["value"] for facet in results.get_facets().get("doc_id", [])]


def index_definition(index_name: str) -> Any:
    """The search index schema: key, filterable doc_type and doc_id, searchable text fields."""
    models = require("azure.search.documents.indexes.models")
    string = models.SearchFieldDataType.String
    return models.SearchIndex(
        name=index_name,
        fields=[
            models.SimpleField(name="passage_key", type=string, key=True),
            models.SimpleField(name="passage_id", type=string, filterable=True, sortable=True),
            models.SimpleField(name="doc_id", type=string, filterable=True, facetable=True),
            models.SearchableField(name="title"),
            models.SearchableField(name="section"),
            models.SearchableField(name="text"),
            models.SimpleField(name="pack", type=string, filterable=True),
            models.SimpleField(name="version", type=string, filterable=True),
            models.SimpleField(name="doc_type", type=string, filterable=True),
            models.SimpleField(
                name="references", type=models.SearchFieldDataType.Collection(string)
            ),
            models.SimpleField(name="content_hash", type=string),
        ],
    )


def index_packs(
    index_client: Any,
    search_client: Any,
    pack_dirs: Sequence[Path],
    *,
    index_name: str,
    prune: bool = True,
) -> int:
    """Create or update the index and upload the pack passages. Returns the passage count.

    Passage IDs and content hashes come from load_packs, so they equal the local index. With
    prune, documents that are no longer in the packs are deleted so a retired passage cannot
    be cited. index_client is an azure.search.documents.indexes.SearchIndexClient and
    search_client an azure.search.documents.SearchClient for the same index.
    """
    if not _INDEX_NAME.match(index_name):
        raise ConfigurationError("The search index name is not valid")
    passages = load_packs(list(pack_dirs))
    if not passages:
        raise ConfigurationError("The policy packs contain no passages to index")
    for passage in passages:
        if not PASSAGE_ID.match(passage.passage_id) or not IDENTIFIER.match(passage.doc_id):
            raise ConfigurationError(
                f"Passage {passage.passage_id} has an identifier that cannot be filtered or cited"
            )
    index_client.create_or_update_index(index_definition(index_name))
    documents = [passage_document(p) for p in passages]
    failed: list[str] = []
    for start in range(0, len(documents), UPLOAD_BATCH):
        results = search_client.upload_documents(documents=documents[start : start + UPLOAD_BATCH])
        failed.extend(str(r.key) for r in results if not r.succeeded)
    if failed:
        raise ConfigurationError(f"The search index rejected {len(failed)} passage(s)")
    if prune:
        current = {doc["passage_key"] for doc in documents}
        existing = {
            hit["passage_key"]
            for hit in search_client.search(search_text="*", select=["passage_key"])
        }
        stale = sorted(existing - current)
        if stale:
            search_client.delete_documents(documents=[{"passage_key": key} for key in stale])
    return len(passages)


def publish_policy_index(
    profile: ClientProfile, deps: Mapping[str, Any] | None = None, *, prune: bool = True
) -> int:
    """Create or update the search index from the profile's policy packs.

    Publishing needs more than the running app does: Search Service Contributor to create the
    index and Search Index Data Contributor to upload. The app itself needs Search Index Data
    Reader only. Injected search_index_client and search_upload_client replace the SDK clients.
    """
    deps = deps or {}
    endpoint = _https_endpoint(setting(profile.azure.search_endpoint, "search_endpoint"))
    index_name = setting(profile.azure.search_index, "search_index")
    if not _INDEX_NAME.match(index_name):
        raise ConfigurationError("azure.search_index is not a valid index name")
    token = credential(deps)
    indexes = deps.get("search_index_client") or require(
        "azure.search.documents.indexes"
    ).SearchIndexClient(endpoint=endpoint, credential=token)
    store = deps.get("search_upload_client") or require("azure.search.documents").SearchClient(
        endpoint=endpoint, index_name=index_name, credential=token
    )
    return index_packs(indexes, store, profile.policy_packs, index_name=index_name, prune=prune)


def _https_endpoint(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ConfigurationError(
            "azure.search_endpoint must be an https URL without embedded credentials"
        )
    return endpoint


def build_knowledge(profile: ClientProfile, deps: Mapping[str, Any]) -> AzureAiSearchKnowledgeIndex:
    """Build the index adapter, using an injected search_client when present."""
    endpoint = setting(profile.azure.search_endpoint, "search_endpoint")
    index_name = setting(profile.azure.search_index, "search_index")
    client = deps.get("search_client")
    if client is None:
        if not _INDEX_NAME.match(index_name):
            raise ConfigurationError("azure.search_index is not a valid index name")
        client = SdkSearchClient(_https_endpoint(endpoint), index_name, credential(deps))
    return AzureAiSearchKnowledgeIndex(client)
