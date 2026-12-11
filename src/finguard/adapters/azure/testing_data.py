"""Test doubles for the Azure data-plane adapters. These are not production adapters.

Each fake stands in for one Azure service client so the adapters can be exercised without an
Azure subscription. They answer from the local reference implementations, which means a parity
test compares an Azure adapter with the local adapter on the same data:

* FakeOneLakeClient serves tables and the manifest from a local dataset directory.
* FakeScoringClient wraps a real ModelScorer; FixedScoringClient returns one constant response.
* FakeGqlClient answers each named GQL query with rows derived from NetworkXGraphProvider, so
  the row mapping in FabricGraphProvider is what is under test. It also refuses any GQL text
  or parameter set other than the adapter's own templates.
* FakeSearchClient evaluates the OData filters the adapter builds (and rejects anything it does
  not understand, as the service would) and ranks with the local BM25 index.
* FakeSearchIndexClient and FakeSdkSearchClient record index creation and document uploads in
  the shape of the azure-search-documents clients, for index_packs.

Written and tested against fakes; not validated against live Azure services.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from finguard.adapters.azure.graph import QUERIES, QUERY_PARAMS
from finguard.adapters.azure.knowledge import passage_document, passage_key
from finguard.adapters.local.graph import NetworkXGraphProvider
from finguard.adapters.local.knowledge import BM25KnowledgeIndex, load_packs
from finguard.domain.models import GraphEdgeType, GraphNodeType, PolicyPassage
from finguard.signals.model import ModelScorer
from finguard.synthetic import lakehouse


class FakeOneLakeClient:
    """OneLakeClient backed by a dataset directory written by write_dataset.

    manifest replaces the manifest on disk; manifest_error makes read_manifest raise, which
    simulates a missing or unreadable manifest file.
    """

    def __init__(
        self,
        root: Path | str,
        *,
        manifest: dict[str, Any] | None = None,
        manifest_error: Exception | None = None,
    ) -> None:
        self.root = Path(root)
        self._manifest = manifest
        self._manifest_error = manifest_error
        self.tables_read: list[str] = []

    def read_table(self, name: str) -> Sequence[Any]:
        self.tables_read.append(name)
        return lakehouse.read_table(self.root, name)

    def read_manifest(self) -> dict[str, Any]:
        if self._manifest_error is not None:
            raise self._manifest_error
        if self._manifest is not None:
            return dict(self._manifest)
        return lakehouse.read_manifest(self.root)


def _scoring_response(probability: float, reasons: list[Any], version: str) -> dict[str, Any]:
    return {"probability": probability, "reason_codes": reasons, "model_version": version}


class FakeCredential:
    """Token credential that records the scopes it is asked for. error makes it fail."""

    def __init__(
        self,
        token: str = "fake-token-0001",  # noqa: S107  (a fake credential for tests only)
        *,
        error: Exception | None = None,
    ) -> None:
        self.token = token
        self.error = error
        self.scopes: list[tuple[str, ...]] = []

    def get_token(self, *scopes: str, **kwargs: Any) -> SimpleNamespace:
        self.scopes.append(scopes)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(token=self.token, expires_on=4_102_444_800)


class FakeScoringClient:
    """ScoringClient that scores with a real ModelScorer, as the endpoint's scoring script does."""

    def __init__(self, scorer: ModelScorer) -> None:
        self.scorer = scorer
        self.requests: list[dict[str, float]] = []

    def score(self, features: Mapping[str, float]) -> dict[str, Any]:
        self.requests.append(dict(features))
        stand_in = SimpleNamespace(
            account_id="scoring-request", as_of=datetime(1970, 1, 1, tzinfo=UTC), **features
        )
        result = self.scorer.result_for(stand_in)  # type: ignore[arg-type]
        return _scoring_response(
            result.score,
            [reason.model_dump(mode="json") for reason in result.reason_codes],
            result.model_version or "",
        )


class FixedScoringClient:
    """ScoringClient that returns the same valid response for every request (no model)."""

    def __init__(
        self,
        probability: float = 0.1234,
        model_version: str = "fixed-model-0",
        reason_codes: list[dict[str, Any]] | None = None,
    ) -> None:
        self.probability = probability
        self.model_version = model_version
        self.reason_codes = reason_codes or []
        self.requests: list[dict[str, float]] = []

    def score(self, features: Mapping[str, float]) -> dict[str, Any]:
        self.requests.append(dict(features))
        return _scoring_response(self.probability, list(self.reason_codes), self.model_version)


_COLUMNS: dict[str, tuple[str, ...]] = {
    "neighborhood": (
        "row",
        "node_id",
        "node_type",
        "label",
        "degree",
        "strength",
        "opened_at",
        "os_family",
        "linked_accounts",
        "institution",
        "payer_count",
        "source",
        "target",
        "edge_type",
        "total_amount",
        "count",
        "sessions",
        "first_ts",
        "last_ts",
        "first_seen",
        "last_seen",
    ),
    "shared_attributes": (
        "row",
        "account_id",
        "opened_at",
        "out_value",
        "device_id",
        "beneficiary_id",
        "subject_amount",
    ),
    "fund_flows": (
        "row",
        "account_id",
        "out_value",
        "source",
        "target",
        "edge_type",
        "total_amount",
        "first_ts",
        "last_ts",
    ),
    "community": (
        "row",
        "account_id",
        "opened_at",
        "device_id",
        "beneficiary_id",
        "total_amount",
        "out_value",
        "source",
        "target",
        "source_opened_at",
        "target_opened_at",
    ),
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


class FakeGqlClient:
    """GqlClient that answers the named queries from a NetworkXGraphProvider's graph.

    Rows carry every column of the query (unused ones are None), like a UNION ALL result.
    Unknown accounts produce no rows. The neighbourhood is the ball within hops that does not
    expand hub nodes, as the template describes; the mapping layer applies the rule again.
    """

    def __init__(self, provider: NetworkXGraphProvider) -> None:
        self._p = provider
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def execute(self, name: str, gql: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        self.calls.append((name, gql, dict(params)))
        if QUERIES.get(name) != gql:
            raise ValueError(f"Unexpected GQL text for query {name}")
        if set(params) != QUERY_PARAMS[name]:
            raise ValueError(f"Unexpected parameters for query {name}")
        handler: Callable[..., list[dict[str, Any]]] = getattr(self, f"_{name}")
        return handler(**params)

    @staticmethod
    def _row(query: str, **values: Any) -> dict[str, Any]:
        columns = _COLUMNS[query]
        unknown = set(values) - set(columns)
        if unknown:
            raise ValueError(f"Unknown columns for {query}: {sorted(unknown)}")
        return {column: values.get(column) for column in columns}

    def _opened(self, account_id: str) -> str | None:
        return _iso(self._p._accounts[account_id].opened_at)

    def _strength(self, node: str, und: Any) -> float:
        g = self._p._g
        total = 0.0
        for nbr in und.neighbors(node):
            data = g.get_edge_data(node, nbr) or g.get_edge_data(nbr, node) or {}
            total += float(data.get("total_amount", 0.0)) or float(data.get("sessions", 0)) * 10.0
        return total

    def _node_row(self, node: str, und: Any) -> dict[str, Any]:
        p = self._p
        kind = p._g.nodes[node]["node_type"]
        values: dict[str, Any] = {
            "row": "node",
            "node_id": node,
            "node_type": kind.value,
            "degree": und.degree(node),
            "strength": self._strength(node, und),
        }
        if kind == GraphNodeType.ACCOUNT:
            values.update(label=node, opened_at=self._opened(node))
        elif kind == GraphNodeType.DEVICE:
            device = p._devices[node]
            values.update(
                label=device.model_label,
                os_family=device.os_family,
                linked_accounts=len(p._device_accounts[node]),
            )
        else:
            beneficiary = p._beneficiaries[node]
            values.update(
                label=beneficiary.display_name,
                institution=beneficiary.institution,
                payer_count=len(p._payers[node]),
            )
        return self._row("neighborhood", **values)

    def _neighborhood(
        self, account_id: str, hops: int, hub_cutoff: int, limit: int
    ) -> list[dict[str, Any]]:
        p = self._p
        if account_id not in p._accounts:
            return []
        und = p._g.to_undirected(as_view=True)
        seen = {account_id}
        frontier = [account_id]
        for _ in range(hops):
            following = []
            for node in frontier:
                if node != account_id and und.degree(node) > hub_cutoff:
                    continue
                for nbr in sorted(und.neighbors(node)):
                    if nbr not in seen:
                        seen.add(nbr)
                        following.append(nbr)
            frontier = following
        rows = [self._node_row(node, und) for node in sorted(seen)]
        for src, dst, data in p._g.edges(data=True):
            if src in seen and dst in seen:
                rows.append(
                    self._row(
                        "neighborhood",
                        row="edge",
                        source=src,
                        target=dst,
                        edge_type=data["edge_type"].value,
                        total_amount=data.get("total_amount"),
                        count=data.get("count"),
                        sessions=data.get("sessions"),
                        first_ts=_iso(data.get("first_ts")),
                        last_ts=_iso(data.get("last_ts")),
                        first_seen=_iso(data.get("first_seen")),
                        last_seen=_iso(data.get("last_seen")),
                    )
                )
        return rows

    def _shared_attributes(self, account_id: str) -> list[dict[str, Any]]:
        p = self._p
        if account_id not in p._accounts:
            return []
        rows = [
            self._row(
                "shared_attributes",
                row="subject",
                account_id=account_id,
                opened_at=self._opened(account_id),
                out_value=p._out_value[account_id],
            )
        ]
        for node in sorted(p._g.successors(account_id)):
            if node in p._devices:
                for other in sorted(set(p._device_accounts[node]) - {account_id}):
                    rows.append(
                        self._row(
                            "shared_attributes",
                            row="device",
                            account_id=other,
                            opened_at=self._opened(other),
                            device_id=node,
                        )
                    )
            elif node in p._beneficiaries:
                amount = p._g[account_id][node]["total_amount"]
                for other in sorted(set(p._payers[node]) - {account_id}):
                    rows.append(
                        self._row(
                            "shared_attributes",
                            row="payee",
                            account_id=other,
                            opened_at=self._opened(other),
                            beneficiary_id=node,
                            subject_amount=amount,
                        )
                    )
        return rows

    def _fund_flows(self, account_id: str, max_hops: int, limit: int) -> list[dict[str, Any]]:
        p = self._p
        if account_id not in p._accounts:
            return []
        g = p._g
        rows = [
            self._row(
                "fund_flows",
                row="subject",
                account_id=account_id,
                out_value=p._out_value[account_id],
            )
        ]
        for src, _, data in g.in_edges(account_id, data=True):
            if data["edge_type"] == GraphEdgeType.TRANSFERS_TO:
                rows.append(
                    self._row(
                        "fund_flows",
                        row="upstream",
                        source=src,
                        target=account_id,
                        edge_type=data["edge_type"].value,
                        total_amount=data["total_amount"],
                    )
                )
        sources = {account_id}
        frontier = [account_id]
        for _ in range(max_hops - 1):
            following = []
            for node in frontier:
                for succ in sorted(g.successors(node)):
                    if (
                        g[node][succ]["edge_type"] == GraphEdgeType.TRANSFERS_TO
                        and succ not in sources
                    ):
                        sources.add(succ)
                        following.append(succ)
            frontier = following
        for node in sorted(sources):
            for succ in sorted(g.successors(node)):
                data = g[node][succ]
                if data["edge_type"] in (
                    GraphEdgeType.TRANSFERS_TO,
                    GraphEdgeType.PAYS_BENEFICIARY,
                ):
                    rows.append(
                        self._row(
                            "fund_flows",
                            row="flow",
                            source=node,
                            target=succ,
                            edge_type=data["edge_type"].value,
                            total_amount=data["total_amount"],
                            first_ts=_iso(data["first_ts"]),
                            last_ts=_iso(data["last_ts"]),
                        )
                    )
        return rows

    def _community(self, account_ids: list[str], limit: int) -> list[dict[str, Any]]:
        p = self._p
        g = p._g
        rows: dict[tuple[Any, ...], dict[str, Any]] = {}

        def add(row: dict[str, Any], *key: Any) -> None:
            rows.setdefault((row["row"], *key), row)

        for account in sorted(set(account_ids)):
            if account not in p._accounts:
                continue
            add(
                self._row(
                    "community", row="account", account_id=account, opened_at=self._opened(account)
                ),
                account,
            )
            for node in sorted(g.successors(account)):
                if node in p._devices:
                    for member in sorted(set(p._device_accounts[node])):
                        add(
                            self._row("community", row="device", device_id=node, account_id=member),
                            node,
                            member,
                        )
                elif node in p._beneficiaries:
                    for payer in sorted(set(p._payers[node])):
                        add(
                            self._row(
                                "community",
                                row="payee",
                                beneficiary_id=node,
                                account_id=payer,
                                opened_at=self._opened(payer),
                                total_amount=g[payer][node]["total_amount"],
                                out_value=p._out_value[payer],
                            ),
                            node,
                            payer,
                        )
            for src, dst, data in [
                *g.in_edges(account, data=True),
                *g.out_edges(account, data=True),
            ]:
                if data["edge_type"] == GraphEdgeType.TRANSFERS_TO:
                    add(
                        self._row(
                            "community",
                            row="transfer",
                            source=src,
                            target=dst,
                            total_amount=data["total_amount"],
                            source_opened_at=self._opened(src),
                            target_opened_at=self._opened(dst),
                        ),
                        src,
                        dst,
                    )
        return list(rows.values())


_TOKEN = re.compile(
    r"\s*(?:(?P<lpar>\()|(?P<rpar>\))|(?P<kw>and|or|eq)(?![A-Za-z0-9_])"
    r"|(?P<field>doc_type|doc_id)(?![A-Za-z0-9_])|'(?P<lit>(?:[^']|'')*)')"
)


def parse_odata_filter(text: str | None) -> Callable[[Mapping[str, Any]], bool]:
    """Compile the OData subset the knowledge adapter emits into a predicate.

    Supported: field eq 'literal' with doubled single quotes, or, and, and parentheses over
    doc_type and doc_id. Anything else raises ValueError, as the service would answer 400.
    """
    if text is None:
        return lambda doc: True
    tokens: list[tuple[str, str]] = []
    pos = 0
    while text[pos:].strip():
        match = _TOKEN.match(text, pos)
        if match is None or match.end() == pos:
            raise ValueError("Invalid filter expression")
        kind = match.lastgroup or ""
        value = match.group(kind)
        tokens.append((kind, value.replace("''", "'") if kind == "lit" else value))
        pos = match.end()
    index = 0

    def peek() -> tuple[str, str]:
        return tokens[index] if index < len(tokens) else ("end", "")

    def take(kind: str, value: str | None = None) -> str:
        nonlocal index
        got_kind, got_value = peek()
        if got_kind != kind or (value is not None and got_value != value):
            raise ValueError("Invalid filter expression")
        index += 1
        return got_value

    def comparison() -> Callable[[Mapping[str, Any]], bool]:
        field = take("field")
        take("kw", "eq")
        literal = take("lit")
        return lambda doc: doc.get(field) == literal

    def term() -> Callable[[Mapping[str, Any]], bool]:
        if peek()[0] != "lpar":
            return comparison()
        take("lpar")
        parts = [comparison()]
        while peek() == ("kw", "or"):
            take("kw", "or")
            parts.append(comparison())
        take("rpar")
        return lambda doc: any(part(doc) for part in parts)

    clauses = [term()]
    while peek() == ("kw", "and"):
        take("kw", "and")
        clauses.append(term())
    if index != len(tokens):
        raise ValueError("Invalid filter expression")
    return lambda doc: all(clause(doc) for clause in clauses)


def _passage(doc: Mapping[str, Any]) -> PolicyPassage:
    return PolicyPassage(
        passage_id=doc["passage_id"],
        doc_id=doc["doc_id"],
        title=doc["title"],
        section=doc["section"],
        text=doc["text"],
        pack=doc["pack"],
        version=doc["version"],
        doc_type=doc["doc_type"],
        references=list(doc["references"]),
        content_hash=doc["content_hash"],
    )


class FakeSearchClient:
    """SearchClientLike over in-memory index documents, ranked with the local BM25 index."""

    def __init__(self, documents: Iterable[Mapping[str, Any]] = ()) -> None:
        self.documents: dict[str, dict[str, Any]] = {d["passage_key"]: dict(d) for d in documents}
        self.queries: list[dict[str, Any]] = []
        self._bm25 = BM25KnowledgeIndex([_passage(d) for d in self.documents.values()])

    @classmethod
    def from_packs(cls, pack_dirs: Sequence[Path]) -> FakeSearchClient:
        return cls(passage_document(p) for p in load_packs(list(pack_dirs)))

    def search(self, query: str, *, odata_filter: str | None, top: int) -> list[dict[str, Any]]:
        self.queries.append({"query": query, "odata_filter": odata_filter, "top": top})
        matches = parse_odata_filter(odata_filter)
        ranked = self._bm25.search(query, k=max(len(self.documents), 1))
        hits = []
        for passage in ranked:
            doc = self.documents[passage_key(passage.passage_id)]
            if matches(doc):
                hits.append({**doc, "@search.score": passage.score})
        return hits[:top]

    def get_document(self, key: str) -> dict[str, Any]:
        try:
            return dict(self.documents[key])
        except KeyError:
            raise KeyError(key) from None

    def list_doc_ids(self) -> list[str]:
        return sorted({d["doc_id"] for d in self.documents.values()})


class FakeSearchIndexClient:
    """Records the index definitions passed to create_or_update_index."""

    def __init__(self) -> None:
        self.indexes: list[Any] = []

    def create_or_update_index(self, index: Any) -> Any:
        self.indexes.append(index)
        return index


@dataclass(frozen=True)
class IndexingResult:
    key: str
    succeeded: bool
    error_message: str | None = None


class FakeSdkSearchClient:
    """In-memory store with the write and listing surface of azure.search.documents.SearchClient."""

    def __init__(self, *, reject_keys: Iterable[str] = ()) -> None:
        self.documents: dict[str, dict[str, Any]] = {}
        self.batches: list[int] = []
        self.deleted: list[str] = []
        self._reject = set(reject_keys)

    def upload_documents(self, documents: Sequence[Mapping[str, Any]]) -> list[IndexingResult]:
        self.batches.append(len(documents))
        results = []
        for doc in documents:
            key = doc["passage_key"]
            ok = key not in self._reject
            if ok:
                self.documents[key] = dict(doc)
            results.append(IndexingResult(key, ok, None if ok else "rejected"))
        return results

    def delete_documents(self, documents: Sequence[Mapping[str, Any]]) -> list[IndexingResult]:
        results = []
        for doc in documents:
            key = doc["passage_key"]
            self.documents.pop(key, None)
            self.deleted.append(key)
            results.append(IndexingResult(key, True))
        return results

    def search(
        self, search_text: str = "*", *, select: Sequence[str] | None = None
    ) -> list[dict[str, Any]]:
        return [{field: doc[field] for field in (select or doc)} for doc in self.documents.values()]

    def as_search_client(self) -> FakeSearchClient:
        return FakeSearchClient(self.documents.values())
