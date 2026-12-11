"""GraphProvider over a Microsoft Fabric graph, queried with GQL.

STATUS: written and tested against fakes; NOT validated against live Azure services.

NOT VALIDATED: the GQL text below, the assumed graph model and the default HTTP client.

The public beta GQL HTTP API (POST /v1/workspaces/{workspace}/graphModels/{graph}/executeQuery)
documents only a "query" request field. The adapter and the GqlClient protocol keep bound
parameters separate from the query text and the default client sends them in a "parameters"
field; whether the service honours that field is not validated. If it does not, the query
fails and the adapter fails closed. Values are never interpolated into the GQL text.

Assumed graph model (labels and properties the queries read):
* Account, Device and Beneficiary nodes carry node_id, plus node_type, label, degree (distinct
  undirected neighbours) and strength (sum of incident edge weights, as NetworkXGraphProvider
  defines it). Account adds opened_at and out_value (total non-external outflow), Device adds
  os_family and linked_accounts, Beneficiary adds institution and payer_count.
* USES_DEVICE edges carry first_seen, last_seen and sessions. TRANSFERS_TO and PAYS_BENEFICIARY
  edges are aggregated per account and counterparty with edge_type, total_amount, count,
  first_ts and last_ts.

Each named query returns rows tagged by a "row" column. The semantics that cannot be pushed
into GQL are applied here on the returned rows with the same thresholds, ordering and limits
as NetworkXGraphProvider: the hub rule and max_nodes truncation of the neighbourhood, the
materiality filters of fund flows, and the device, payee and transfer links of a community.
A community is found by expanding from the subject one batch of accounts at a time. A result
that reaches the row limit, or a community that exceeds the expansion bounds, raises
InvestigationError instead of returning a partial view.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from finguard.adapters.azure._sdk import credential, setting
from finguard.config.profile import ClientProfile
from finguard.domain.canonical import short_hash
from finguard.domain.models import (
    GraphEdge,
    GraphEdgeType,
    GraphFinding,
    GraphFindingKind,
    GraphNode,
    GraphNodeType,
    GraphView,
    Scalar,
    UtcDatetime,
)
from finguard.errors import ConfigurationError, InvestigationError, NotFoundError

FABRIC_API = "https://api.fabric.microsoft.com"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"

# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
ACCOUNT_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}\Z")
_FABRIC_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")

MAX_NEIGHBORHOOD_HOPS = 3
MAX_FLOW_HOPS = 4
MAX_NODES_LIMIT = 500
ROW_LIMIT = 5000
COMMUNITY_BATCH = 50
MAX_COMMUNITY_ROUNDS = 20
MAX_COMMUNITY_ACCOUNTS = 500

# Thresholds shared with NetworkXGraphProvider.
YOUNG_ACCOUNT_DAYS = 120
BURST_WINDOW_DAYS = 21
DEVICE_COMMUNITY_MAX_ACCOUNTS = 8
PAYEE_COMMUNITY_MAX_PAYERS = 12
PAYEE_COMMUNITY_MIN_SHARE = 0.40
FIRST_HOP_MIN_SHARE = 0.05
NEXT_HOP_MIN_RATIO = 0.20
DEFAULT_HUB_CUTOFF = 15

NEIGHBORHOOD_GQL = """\
MATCH (n:Account {node_id: $account_id})
RETURN DISTINCT 'node' AS row, n.node_id AS node_id, n.node_type AS node_type, n.label AS label,
  n.degree AS degree, n.strength AS strength, n.opened_at AS opened_at,
  n.os_family AS os_family, n.linked_accounts AS linked_accounts,
  n.institution AS institution, n.payer_count AS payer_count,
  NULL AS source, NULL AS target, NULL AS edge_type, NULL AS total_amount, NULL AS count,
  NULL AS sessions, NULL AS first_ts, NULL AS last_ts, NULL AS first_seen, NULL AS last_seen
UNION ALL
MATCH (c:Account {node_id: $account_id})
MATCH p = (c) (()-[]-(m WHERE m.degree <= $hub_cutoff)){0,2} ()-[]-(n)
WHERE path_length(p) <= $hops
RETURN DISTINCT 'node' AS row, n.node_id AS node_id, n.node_type AS node_type, n.label AS label,
  n.degree AS degree, n.strength AS strength, n.opened_at AS opened_at,
  n.os_family AS os_family, n.linked_accounts AS linked_accounts,
  n.institution AS institution, n.payer_count AS payer_count,
  NULL AS source, NULL AS target, NULL AS edge_type, NULL AS total_amount, NULL AS count,
  NULL AS sessions, NULL AS first_ts, NULL AS last_ts, NULL AS first_seen, NULL AS last_seen
LIMIT $limit
UNION ALL
MATCH (c:Account {node_id: $account_id})
MATCH (a)-[e]->(b)
WHERE (a = c OR EXISTS {
    MATCH p = (c) (()-[]-(m WHERE m.degree <= $hub_cutoff)){0,2} ()-[]-(a)
    WHERE path_length(p) <= $hops })
  AND (b = c OR EXISTS {
    MATCH q = (c) (()-[]-(m WHERE m.degree <= $hub_cutoff)){0,2} ()-[]-(b)
    WHERE path_length(q) <= $hops })
RETURN DISTINCT 'edge' AS row, NULL AS node_id, NULL AS node_type, NULL AS label,
  NULL AS degree, NULL AS strength, NULL AS opened_at, NULL AS os_family,
  NULL AS linked_accounts, NULL AS institution, NULL AS payer_count,
  a.node_id AS source, b.node_id AS target, e.edge_type AS edge_type,
  e.total_amount AS total_amount, e.count AS count, e.sessions AS sessions,
  e.first_ts AS first_ts, e.last_ts AS last_ts, e.first_seen AS first_seen,
  e.last_seen AS last_seen
LIMIT $limit
"""

SHARED_ATTRIBUTES_GQL = """\
MATCH (s:Account {node_id: $account_id})
RETURN 'subject' AS row, s.node_id AS account_id, s.opened_at AS opened_at,
  s.out_value AS out_value, NULL AS device_id, NULL AS beneficiary_id, NULL AS subject_amount
UNION ALL
MATCH (s:Account {node_id: $account_id})-[:USES_DEVICE]->(d:Device)<-[:USES_DEVICE]-(o:Account)
WHERE o.node_id <> s.node_id
RETURN DISTINCT 'device' AS row, o.node_id AS account_id, o.opened_at AS opened_at,
  NULL AS out_value, d.node_id AS device_id, NULL AS beneficiary_id, NULL AS subject_amount
UNION ALL
MATCH (s:Account {node_id: $account_id})-[t:PAYS_BENEFICIARY]->(b:Beneficiary)
  <-[:PAYS_BENEFICIARY]-(o:Account)
WHERE o.node_id <> s.node_id
RETURN DISTINCT 'payee' AS row, o.node_id AS account_id, o.opened_at AS opened_at,
  NULL AS out_value, NULL AS device_id, b.node_id AS beneficiary_id,
  t.total_amount AS subject_amount
"""

FUND_FLOWS_GQL = """\
MATCH (s:Account {node_id: $account_id})
RETURN 'subject' AS row, s.node_id AS account_id, s.out_value AS out_value,
  NULL AS source, NULL AS target, NULL AS edge_type, NULL AS total_amount,
  NULL AS first_ts, NULL AS last_ts
UNION ALL
MATCH (u:Account)-[t:TRANSFERS_TO]->(s:Account {node_id: $account_id})
RETURN 'upstream' AS row, NULL AS account_id, NULL AS out_value, u.node_id AS source,
  s.node_id AS target, t.edge_type AS edge_type, t.total_amount AS total_amount,
  NULL AS first_ts, NULL AS last_ts
UNION ALL
MATCH (s:Account {node_id: $account_id})
MATCH p = (s)-[:TRANSFERS_TO]->{0,3}(a:Account)
WHERE path_length(p) <= $max_hops - 1
MATCH (a)-[f:TRANSFERS_TO|PAYS_BENEFICIARY]->(b)
RETURN DISTINCT 'flow' AS row, NULL AS account_id, NULL AS out_value, a.node_id AS source,
  b.node_id AS target, f.edge_type AS edge_type, f.total_amount AS total_amount,
  f.first_ts AS first_ts, f.last_ts AS last_ts
LIMIT $limit
"""

COMMUNITY_GQL = """\
MATCH (a:Account)
WHERE a.node_id IN $account_ids
RETURN 'account' AS row, a.node_id AS account_id, a.opened_at AS opened_at,
  NULL AS device_id, NULL AS beneficiary_id, NULL AS total_amount, NULL AS out_value,
  NULL AS source, NULL AS target, NULL AS source_opened_at, NULL AS target_opened_at
UNION ALL
MATCH (a:Account)-[:USES_DEVICE]->(d:Device)
WHERE a.node_id IN $account_ids
MATCH (m:Account)-[:USES_DEVICE]->(d)
RETURN DISTINCT 'device' AS row, m.node_id AS account_id, NULL AS opened_at,
  d.node_id AS device_id, NULL AS beneficiary_id, NULL AS total_amount, NULL AS out_value,
  NULL AS source, NULL AS target, NULL AS source_opened_at, NULL AS target_opened_at
LIMIT $limit
UNION ALL
MATCH (a:Account)-[:PAYS_BENEFICIARY]->(b:Beneficiary)
WHERE a.node_id IN $account_ids
MATCH (p:Account)-[t:PAYS_BENEFICIARY]->(b)
RETURN DISTINCT 'payee' AS row, p.node_id AS account_id, p.opened_at AS opened_at,
  NULL AS device_id, b.node_id AS beneficiary_id, t.total_amount AS total_amount,
  p.out_value AS out_value, NULL AS source, NULL AS target,
  NULL AS source_opened_at, NULL AS target_opened_at
LIMIT $limit
UNION ALL
MATCH (u:Account)-[t:TRANSFERS_TO]->(v:Account)
WHERE u.node_id IN $account_ids OR v.node_id IN $account_ids
RETURN DISTINCT 'transfer' AS row, NULL AS account_id, NULL AS opened_at,
  NULL AS device_id, NULL AS beneficiary_id, t.total_amount AS total_amount,
  NULL AS out_value, u.node_id AS source, v.node_id AS target,
  u.opened_at AS source_opened_at, v.opened_at AS target_opened_at
LIMIT $limit
"""

QUERIES: dict[str, str] = {
    "neighborhood": NEIGHBORHOOD_GQL,
    "shared_attributes": SHARED_ATTRIBUTES_GQL,
    "fund_flows": FUND_FLOWS_GQL,
    "community": COMMUNITY_GQL,
}
QUERY_PARAMS: dict[str, frozenset[str]] = {
    "neighborhood": frozenset({"account_id", "hops", "hub_cutoff", "limit"}),
    "shared_attributes": frozenset({"account_id"}),
    "fund_flows": frozenset({"account_id", "max_hops", "limit"}),
    "community": frozenset({"account_ids", "limit"}),
}

Amount = Annotated[float, Field(allow_inf_nan=False)]


class _Row(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class NodeRow(_Row):
    row: Literal["node"]
    node_id: str
    node_type: GraphNodeType
    label: str
    degree: int
    strength: Amount = 0.0
    opened_at: UtcDatetime | None = None
    os_family: str | None = None
    linked_accounts: int | None = None
    institution: str | None = None
    payer_count: int | None = None

    @model_validator(mode="after")
    def _complete(self) -> NodeRow:
        required = {
            GraphNodeType.ACCOUNT: (self.opened_at,),
            GraphNodeType.DEVICE: (self.os_family, self.linked_accounts),
            GraphNodeType.BENEFICIARY: (self.institution, self.payer_count),
        }
        if self.node_type not in required:
            raise ValueError("unsupported node type")
        if any(value is None for value in required[self.node_type]):
            raise ValueError("node row lacks the attributes of its type")
        return self


class EdgeRow(_Row):
    row: Literal["edge"]
    source: str
    target: str
    edge_type: GraphEdgeType
    total_amount: Amount | None = None
    count: int | None = None
    sessions: int | None = None
    first_ts: UtcDatetime | None = None
    last_ts: UtcDatetime | None = None
    first_seen: UtcDatetime | None = None
    last_seen: UtcDatetime | None = None


class SharedSubjectRow(_Row):
    row: Literal["subject"]
    account_id: str
    opened_at: UtcDatetime
    out_value: Amount = 0.0


class SharedDeviceRow(_Row):
    row: Literal["device"]
    device_id: str
    account_id: str
    opened_at: UtcDatetime


class SharedPayeeRow(_Row):
    row: Literal["payee"]
    beneficiary_id: str
    account_id: str
    opened_at: UtcDatetime
    subject_amount: Amount


class FlowSubjectRow(_Row):
    row: Literal["subject"]
    account_id: str
    out_value: Amount = 0.0


class UpstreamRow(_Row):
    row: Literal["upstream"]
    source: str
    total_amount: Amount


class FlowRow(_Row):
    row: Literal["flow"]
    source: str
    target: str
    edge_type: GraphEdgeType
    total_amount: Amount
    first_ts: UtcDatetime
    last_ts: UtcDatetime


class AccountRow(_Row):
    row: Literal["account"]
    account_id: str
    opened_at: UtcDatetime


class MemberDeviceRow(_Row):
    row: Literal["device"]
    device_id: str
    account_id: str


class MemberPayeeRow(_Row):
    row: Literal["payee"]
    beneficiary_id: str
    account_id: str
    opened_at: UtcDatetime
    total_amount: Amount
    out_value: Amount = 0.0


class TransferRow(_Row):
    row: Literal["transfer"]
    source: str
    target: str
    total_amount: Amount
    source_opened_at: UtcDatetime
    target_opened_at: UtcDatetime


def _rows_of(*models: Any) -> TypeAdapter[list[Any]]:
    union = models[0]
    for model in models[1:]:
        union = union | model
    return TypeAdapter(list[Annotated[union, Field(discriminator="row")]])


_NEIGHBORHOOD_ROWS = _rows_of(NodeRow, EdgeRow)
_SHARED_ROWS = _rows_of(SharedSubjectRow, SharedDeviceRow, SharedPayeeRow)
_FLOW_ROWS = _rows_of(FlowSubjectRow, UpstreamRow, FlowRow)
_COMMUNITY_ROWS = _rows_of(AccountRow, MemberDeviceRow, MemberPayeeRow, TransferRow)


@runtime_checkable
class GqlClient(Protocol):
    """Runs a named GQL query and returns its rows as dicts keyed by column name."""

    def execute(self, name: str, gql: str, params: Mapping[str, Any]) -> list[dict[str, Any]]: ...


def default_endpoint(workspace_id: str, graph_id: str) -> str:
    for value, name in ((workspace_id, "fabric_workspace_id"), (graph_id, "fabric_graph_id")):
        if not _FABRIC_ID.match(value):
            raise ConfigurationError(
                f"The Azure setting azure.{name} is not a valid Fabric identifier"
            )
    return f"{FABRIC_API}/v1/workspaces/{workspace_id}/graphModels/{graph_id}/executeQuery"


class HttpGqlClient:
    """Thin httpx client for the Fabric GQL HTTP API with an Entra bearer token.

    Handles the documented response envelope (status, result.data, nextPage continuation and
    truncation warnings). It fails closed on any error status, truncated result or oversized
    response, and reports only status codes, never response bodies.
    """

    def __init__(
        self,
        endpoint: str,
        token_credential: Any,
        *,
        timeout: float = 60.0,
        max_polls: int = 10,
        poll_interval: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not endpoint.startswith("https://"):
            raise ConfigurationError("The Fabric graph endpoint must be an https URL")
        self._endpoint = endpoint
        self._credential = token_credential
        self._timeout = timeout
        self._max_polls = max_polls
        self._poll_interval = poll_interval
        self._sleep = sleep
        self._http = http_client or httpx.Client(timeout=timeout)

    def _headers(self) -> dict[str, str]:
        try:
            token = self._credential.get_token(FABRIC_SCOPE).token
        except Exception as exc:
            raise InvestigationError(
                f"A token for the Fabric graph could not be acquired ({type(exc).__name__})"
            ) from None
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def execute(self, name: str, gql: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        headers = self._headers()
        body = {"query": gql, "parameters": dict(params)}
        query: dict[str, str] = {"beta": "true"}
        for _ in range(self._max_polls + 1):
            try:
                response = self._http.post(
                    self._endpoint, params=query, json=body, headers=headers, timeout=self._timeout
                )
            except httpx.HTTPError as exc:
                raise InvestigationError(
                    f"The Fabric graph query {name} failed ({type(exc).__name__})"
                ) from None
            if not response.is_success:
                raise InvestigationError(
                    f"The Fabric graph query {name} returned HTTP {response.status_code}"
                )
            try:
                payload = response.json()
                status = payload["status"]
                code = str(status["code"])
                result = payload["result"]
                next_page = result.get("nextPage")
                extra = [
                    s
                    for holder in (payload, status, result)
                    for s in holder.get("additionalStatuses") or []
                ]
                rows = result.get("data") or []
                kind = result.get("kind")
            except (ValueError, KeyError, TypeError, AttributeError):
                raise InvestigationError(
                    f"The Fabric graph query {name} returned an unexpected response"
                ) from None
            if next_page:
                query = {"beta": "true", "continuationToken": str(next_page)}
                self._sleep(self._poll_interval)
                continue
            if code not in {"00000", "01000", "02000"}:
                raise InvestigationError(f"The Fabric graph query {name} failed (status {code})")
            if any(isinstance(s, dict) and s.get("code") == "01000" for s in extra):
                raise InvestigationError(f"The Fabric graph query {name} result was truncated")
            if kind != "TABLE" or not isinstance(rows, list):
                raise InvestigationError(
                    f"The Fabric graph query {name} returned an unexpected result"
                )
            return rows
        raise InvestigationError(f"The Fabric graph query {name} did not complete in time")


def _finding_id(**identity: Any) -> str:
    return f"GF-{short_hash(identity, 10).upper()}"


def _iso(value: datetime) -> str:
    return value.isoformat()


def _check_id(account_id: Any) -> str:
    if not isinstance(account_id, str) or not ACCOUNT_ID.match(account_id):
        raise ValueError("Invalid account identifier")
    return account_id


def _check_range(value: Any, low: int, high: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value


class FabricGraphProvider:
    """GraphProvider that maps GQL result rows to the same views and findings as NetworkX."""

    name = "fabric-graph"

    def __init__(
        self,
        client: GqlClient,
        *,
        as_of: datetime,
        hub_cutoff: int = DEFAULT_HUB_CUTOFF,
        row_limit: int = ROW_LIMIT,
    ) -> None:
        self.client = client
        self.as_of = as_of
        self.hub_cutoff = hub_cutoff
        self.row_limit = row_limit

    def _query(
        self, name: str, params: dict[str, Any], adapter: TypeAdapter[list[Any]]
    ) -> list[Any]:
        try:
            raw = self.client.execute(name, QUERIES[name], params)
        except InvestigationError:
            raise
        except Exception as exc:
            raise InvestigationError(
                f"The Fabric graph query {name} failed ({type(exc).__name__})"
            ) from None
        if not isinstance(raw, list):
            raise InvestigationError(f"The Fabric graph query {name} returned an unexpected result")
        if len(raw) >= self.row_limit:
            raise InvestigationError(
                f"The Fabric graph query {name} reached the row limit; refusing a partial result"
            )
        try:
            return adapter.validate_python(raw)
        except ValidationError:
            raise InvestigationError(
                f"The Fabric graph query {name} returned rows of an unexpected shape"
            ) from None

    def _age_days(self, opened_at: datetime) -> float:
        return (self.as_of - opened_at).total_seconds() / 86400.0

    def _node(self, row: NodeRow, center: str) -> GraphNode:
        attrs: dict[str, Scalar] = {"is_center": row.node_id == center}
        if row.node_type == GraphNodeType.ACCOUNT and row.opened_at is not None:
            attrs.update(
                opened_at=_iso(row.opened_at), age_days=round(self._age_days(row.opened_at), 1)
            )
            label = row.node_id
        elif row.node_type == GraphNodeType.DEVICE:
            attrs.update(os_family=row.os_family, linked_accounts=row.linked_accounts)
            label = row.label
        else:
            attrs.update(institution=row.institution, payer_count=row.payer_count)
            label = row.label
        return GraphNode(node_id=row.node_id, node_type=row.node_type, label=label, attrs=attrs)

    @staticmethod
    def _edge(row: EdgeRow) -> GraphEdge:
        attrs: dict[str, Scalar] = {}
        if row.total_amount:
            attrs["total_amount"] = round(row.total_amount, 2)
        if row.count is not None:
            attrs["count"] = row.count
        if row.sessions is not None:
            attrs["sessions"] = row.sessions
        for key in ("first_ts", "last_ts", "first_seen", "last_seen"):
            value = getattr(row, key)
            if value is not None:
                attrs[key] = _iso(value)
        return GraphEdge(source=row.source, target=row.target, edge_type=row.edge_type, attrs=attrs)

    def neighborhood(self, account_id: str, hops: int = 2, max_nodes: int = 60) -> GraphView:
        _check_id(account_id)
        _check_range(hops, 1, MAX_NEIGHBORHOOD_HOPS, "hops")
        _check_range(max_nodes, 1, MAX_NODES_LIMIT, "max_nodes")
        rows = self._query(
            "neighborhood",
            {
                "account_id": account_id,
                "hops": hops,
                "hub_cutoff": self.hub_cutoff,
                "limit": self.row_limit,
            },
            _NEIGHBORHOOD_ROWS,
        )
        nodes = {r.node_id: r for r in rows if isinstance(r, NodeRow)}
        if account_id not in nodes:
            raise NotFoundError(f"Unknown account: {account_id}")
        edges: dict[tuple[str, str], EdgeRow] = {}
        neighbors: dict[str, set[str]] = defaultdict(set)
        for r in rows:
            if isinstance(r, EdgeRow) and r.source in nodes and r.target in nodes:
                edges.setdefault((r.source, r.target), r)
                neighbors[r.source].add(r.target)
                neighbors[r.target].add(r.source)
        dist = {account_id: 0}
        frontier = [account_id]
        for hop in range(1, hops + 1):
            following = []
            for node in frontier:
                if node != account_id and nodes[node].degree > self.hub_cutoff:
                    continue
                for nbr in sorted(neighbors[node]):
                    if nbr not in dist:
                        dist[nbr] = hop
                        following.append(nbr)
            frontier = following
        ordered = sorted(dist, key=lambda n: (dist[n], -nodes[n].strength, n))
        keep = set(ordered[:max_nodes]) | {account_id}
        return GraphView(
            center_id=account_id,
            hops=hops,
            nodes=[self._node(nodes[n], account_id) for n in sorted(keep)],
            edges=[
                self._edge(edge)
                for (src, dst), edge in sorted(edges.items())
                if src in keep and dst in keep
            ],
            truncated=len(ordered) > max_nodes,
        )

    def shared_attributes(self, account_id: str) -> list[GraphFinding]:
        _check_id(account_id)
        rows = self._query("shared_attributes", {"account_id": account_id}, _SHARED_ROWS)
        subject = next((r for r in rows if isinstance(r, SharedSubjectRow)), None)
        if subject is None:
            raise NotFoundError(f"Unknown account: {account_id}")
        device_accounts: dict[str, dict[str, datetime]] = defaultdict(dict)
        payee_amount: dict[str, float] = {}
        payee_payers: dict[str, dict[str, datetime]] = defaultdict(dict)
        for r in rows:
            if isinstance(r, SharedDeviceRow) and r.account_id != account_id:
                device_accounts[r.device_id][r.account_id] = r.opened_at
            elif isinstance(r, SharedPayeeRow) and r.account_id != account_id:
                payee_amount[r.beneficiary_id] = r.subject_amount
                payee_payers[r.beneficiary_id][r.account_id] = r.opened_at
        findings: list[GraphFinding] = []
        for dev in sorted(device_accounts):
            opened = device_accounts[dev]
            others = sorted(opened)
            details = [
                {
                    "account_id": a,
                    "opened_at": _iso(opened[a]),
                    "days_from_subject_opening": (opened[a] - subject.opened_at).days,
                }
                for a in others
            ]
            nearby = sum(1 for d in details if abs(d["days_from_subject_opening"]) <= 30)
            findings.append(
                GraphFinding(
                    finding_id=_finding_id(
                        kind="device", subject=account_id, device=dev, others=others
                    ),
                    kind=GraphFindingKind.SHARED_DEVICE,
                    title=f"Device {dev} is shared with {len(others)} other account(s)",
                    description=(
                        f"{len(others)} other account(s) use device {dev}; {nearby} of them were "
                        "opened within 30 days of the subject account."
                    ),
                    subject_id=account_id,
                    node_ids=[dev, *others],
                    metrics={
                        "device_id": dev,
                        "linked_accounts": len(others),
                        "opened_within_30d": nearby,
                    },
                    details=details,
                )
            )
        cutoff = self.as_of - timedelta(days=90)
        for ben in sorted(payee_payers):
            opened = payee_payers[ben]
            payers = sorted(opened)
            amount = payee_amount[ben]
            recent = sum(1 for p in payers if opened[p] >= cutoff)
            share = amount / subject.out_value if subject.out_value else 0.0
            findings.append(
                GraphFinding(
                    finding_id=_finding_id(
                        kind="payee", subject=account_id, payee=ben, payers=payers
                    ),
                    kind=GraphFindingKind.SHARED_BENEFICIARY,
                    title=f"Payee {ben} also receives funds from {len(payers)} other account(s)",
                    description=(
                        f"The subject sent {amount:,.2f} to payee {ben}; "
                        f"{recent} of {len(payers)} other paying accounts opened in the "
                        "last 90 days."
                    ),
                    subject_id=account_id,
                    node_ids=[ben, *payers],
                    metrics={
                        "beneficiary_id": ben,
                        "other_payers": len(payers),
                        "new_payer_share": round(recent / len(payers), 4),
                        "subject_amount": round(amount, 2),
                        "share_of_subject_network_outflow": round(share, 4),
                    },
                    details=[{"account_id": p, "opened_at": _iso(opened[p])} for p in payers],
                )
            )
        return findings

    def fund_flows(self, account_id: str, max_hops: int = 3) -> GraphFinding:
        _check_id(account_id)
        _check_range(max_hops, 1, MAX_FLOW_HOPS, "max_hops")
        rows = self._query(
            "fund_flows",
            {"account_id": account_id, "max_hops": max_hops, "limit": self.row_limit},
            _FLOW_ROWS,
        )
        subject = next((r for r in rows if isinstance(r, FlowSubjectRow)), None)
        if subject is None:
            raise NotFoundError(f"Unknown account: {account_id}")
        upstream = [r.total_amount for r in rows if isinstance(r, UpstreamRow)]
        successors: dict[str, dict[str, FlowRow]] = defaultdict(dict)
        for r in rows:
            if isinstance(r, FlowRow):
                successors[r.source].setdefault(r.target, r)
        first_hop_floor = FIRST_HOP_MIN_SHARE * subject.out_value
        paths: list[dict[str, Any]] = []

        def material(data: FlowRow, edges: list[FlowRow]) -> bool:
            if not edges:
                return data.total_amount >= first_hop_floor
            return data.total_amount >= NEXT_HOP_MIN_RATIO * edges[-1].total_amount

        def walk(node: str, nodes: list[str], edges: list[FlowRow]) -> None:
            extended = False
            for succ in sorted(successors.get(node, {})):
                data = successors[node][succ]
                if data.edge_type == GraphEdgeType.USES_DEVICE or succ in nodes:
                    continue
                if not material(data, edges):
                    continue
                if edges and data.last_ts < edges[-1].first_ts:
                    continue
                extended = True
                path_nodes, path_edges = [*nodes, succ], [*edges, data]
                if data.edge_type == GraphEdgeType.PAYS_BENEFICIARY or len(path_edges) >= max_hops:
                    paths.append(self._path_record(path_nodes, path_edges))
                else:
                    walk(succ, path_nodes, path_edges)
            if not extended and len(nodes) > 1:
                paths.append(self._path_record(nodes, edges))

        walk(account_id, [account_id], [])
        paths.sort(key=lambda p: (-p["amount"], p["nodes"]))
        terminals = {p["nodes"][-1] for p in paths if p["ends_at"] == "beneficiary"}
        metrics = {
            "upstream_sources": len(upstream),
            "upstream_amount": round(sum(upstream), 2),
            "downstream_paths": len(paths),
            "max_depth": max((p["hops"] for p in paths), default=0),
            "layering_paths": sum(1 for p in paths if p["hops"] >= 2),
            "terminal_beneficiaries": len(terminals),
            "amount_to_beneficiaries": round(
                sum(p["amount"] for p in paths if p["ends_at"] == "beneficiary"), 2
            ),
        }
        description = (
            f"{len(paths)} onward path(s) from the subject; deepest path has "
            f"{metrics['max_depth']} hop(s) "
            f"and {len(terminals)} path(s) end at distinct payee(s)."
            if paths
            else "No onward account or payee flows were found from the subject."
        )
        return GraphFinding(
            finding_id=_finding_id(
                kind="flow", subject=account_id, paths=[p["nodes"] for p in paths]
            ),
            kind=GraphFindingKind.FUND_FLOW,
            title=f"Fund-flow paths from {account_id}",
            description=description,
            subject_id=account_id,
            node_ids=sorted({n for p in paths[:8] for n in p["nodes"]} | {account_id}),
            metrics=metrics,
            details=paths[:8],
        )

    @staticmethod
    def _path_record(nodes: list[str], edges: list[FlowRow]) -> dict[str, Any]:
        return {
            "nodes": nodes,
            "hops": len(edges),
            "amount": round(min(e.total_amount for e in edges), 2),
            "ends_at": (
                "beneficiary"
                if edges[-1].edge_type == GraphEdgeType.PAYS_BENEFICIARY
                else "account"
            ),
        }

    def community(self, account_id: str) -> list[GraphFinding]:
        _check_id(account_id)
        facts = _CommunityFacts(self.as_of)
        queried: set[str] = set()
        frontier = [account_id]
        for _ in range(MAX_COMMUNITY_ROUNDS):
            for start in range(0, len(frontier), COMMUNITY_BATCH):
                batch = frontier[start : start + COMMUNITY_BATCH]
                rows = self._query(
                    "community", {"account_ids": batch, "limit": self.row_limit}, _COMMUNITY_ROWS
                )
                facts.add(rows)
            queried.update(frontier)
            if account_id not in facts.opened:
                raise NotFoundError(f"Unknown account: {account_id}")
            members = facts.component(account_id)
            if len(members) > MAX_COMMUNITY_ACCOUNTS:
                raise InvestigationError(
                    "The linked community is too large to evaluate; refusing a partial result"
                )
            frontier = sorted(members - queried)
            if not frontier:
                if not members <= facts.opened.keys():
                    raise InvestigationError(
                        "The linked community is incomplete; refusing a partial result"
                    )
                return self._community_findings(account_id, sorted(members), facts)
        raise InvestigationError(
            "The linked community needs too many expansion rounds; refusing a partial result"
        )

    def _community_findings(
        self, account_id: str, members: list[str], facts: _CommunityFacts
    ) -> list[GraphFinding]:
        opened = sorted(facts.opened[m] for m in members)
        window = timedelta(days=BURST_WINDOW_DAYS)
        in_window = max(
            (sum(1 for o in opened if start <= o <= start + window) for start in opened), default=0
        )
        ages = sorted(self._age_days(facts.opened[m]) for m in members)
        member_set = set(members)
        shared_devices = sum(
            1 for accounts in facts.device_members.values() if len(member_set & accounts) >= 2
        )
        collectors = {
            ben
            for ben, payers in facts.payee_payers.items()
            if len(member_set & payers.keys()) >= 2
        }
        inflow_outside = sum(
            amount
            for (src, dst), amount in facts.transfer_amount.items()
            if dst in member_set and src not in member_set
        )
        to_collectors = sum(
            facts.payee_payers[ben][m].amount
            for ben in collectors
            for m in member_set
            if m in facts.payee_payers[ben]
        )
        share = in_window / len(members)
        metrics = {
            "size": len(members),
            "median_account_age_days": round(ages[len(ages) // 2], 1),
            "opening_span_days": (opened[-1] - opened[0]).days,
            "accounts_in_densest_window": in_window,
            "burst_window_days": BURST_WINDOW_DAYS,
            "burst_share": round(share, 4),
            "shared_devices": shared_devices,
            "collector_payees": len(collectors),
            "inflow_from_outside_accounts": round(inflow_outside, 2),
            "amount_to_collector_payees": round(to_collectors, 2),
        }
        description = (
            f"Linked community of {len(members)} account(s) connected by shared devices, collector "
            f"payees or transfers; {in_window} opened within a {BURST_WINDOW_DAYS}-day window."
            if len(members) > 1
            else "No linked accounts were found through shared devices, payees or transfers."
        )
        findings = [
            GraphFinding(
                finding_id=_finding_id(kind="community", subject=account_id, members=members),
                kind=GraphFindingKind.COMMUNITY,
                title=f"Linked community of {len(members)} account(s)",
                description=description,
                subject_id=account_id,
                node_ids=members,
                metrics=metrics,
                details=[
                    {"account_id": m, "opened_at": _iso(facts.opened[m])} for m in members[:12]
                ],
            )
        ]
        if len(members) >= 3 and share >= 0.6:
            findings.append(
                GraphFinding(
                    finding_id=_finding_id(kind="burst", subject=account_id, members=members),
                    kind=GraphFindingKind.OPENING_BURST,
                    title=(
                        f"{in_window} of {len(members)} linked accounts opened within "
                        f"{BURST_WINDOW_DAYS} days"
                    ),
                    description=(
                        f"{in_window} of {len(members)} linked accounts were opened inside a "
                        f"{BURST_WINDOW_DAYS}-day window, consistent with coordinated onboarding."
                    ),
                    subject_id=account_id,
                    node_ids=members,
                    metrics={
                        "accounts_in_window": in_window,
                        "community_size": len(members),
                        "window_days": BURST_WINDOW_DAYS,
                        "share": round(share, 4),
                    },
                )
            )
        return findings


class _Payment:
    """One payer's flow to a beneficiary."""

    __slots__ = ("amount", "opened_at", "out_value")

    def __init__(self, amount: float, opened_at: datetime, out_value: float) -> None:
        self.amount = amount
        self.opened_at = opened_at
        self.out_value = out_value


class _CommunityFacts:
    """Link facts gathered batch by batch, and the community they imply."""

    def __init__(self, as_of: datetime) -> None:
        self.as_of = as_of
        self.opened: dict[str, datetime] = {}
        self.device_members: dict[str, set[str]] = defaultdict(set)
        self.payee_payers: dict[str, dict[str, _Payment]] = defaultdict(dict)
        self.transfer_amount: dict[tuple[str, str], float] = {}
        self.transfer_ends: dict[tuple[str, str], tuple[datetime, datetime]] = {}

    def add(self, rows: list[Any]) -> None:
        for r in rows:
            if isinstance(r, AccountRow):
                self.opened[r.account_id] = r.opened_at
            elif isinstance(r, MemberDeviceRow):
                self.device_members[r.device_id].add(r.account_id)
            elif isinstance(r, MemberPayeeRow):
                self.payee_payers[r.beneficiary_id][r.account_id] = _Payment(
                    r.total_amount, r.opened_at, r.out_value
                )
            elif isinstance(r, TransferRow):
                key = (r.source, r.target)
                self.transfer_amount[key] = r.total_amount
                self.transfer_ends[key] = (r.source_opened_at, r.target_opened_at)

    def _young(self, opened_at: datetime) -> bool:
        return (self.as_of - opened_at).total_seconds() / 86400.0 <= YOUNG_ACCOUNT_DAYS

    def component(self, start: str) -> set[str]:
        links: dict[str, set[str]] = defaultdict(set)

        def link(group: list[str]) -> None:
            for other in group[1:]:
                links[group[0]].add(other)
                links[other].add(group[0])

        for accounts in self.device_members.values():
            if 2 <= len(accounts) <= DEVICE_COMMUNITY_MAX_ACCOUNTS:
                link(sorted(accounts))
        for payers in self.payee_payers.values():
            eligible = sorted(
                p
                for p, pay in payers.items()
                if self._young(pay.opened_at)
                and pay.out_value > 0
                and pay.amount / pay.out_value >= PAYEE_COMMUNITY_MIN_SHARE
            )
            if 2 <= len(eligible) <= PAYEE_COMMUNITY_MAX_PAYERS:
                link(eligible)
        for (src, dst), (src_opened, dst_opened) in self.transfer_ends.items():
            if self._young(src_opened) and self._young(dst_opened):
                link([src, dst])
        seen = {start}
        stack = [start]
        while stack:
            for nbr in links[stack.pop()]:
                if nbr not in seen:
                    seen.add(nbr)
                    stack.append(nbr)
        return seen


def build_graph(profile: ClientProfile, deps: Mapping[str, Any]) -> FabricGraphProvider:
    """Build the provider, using an injected gql_client when present.

    The endpoint can be overridden with the gql_endpoint dependency; the default is derived
    from azure.fabric_workspace_id and azure.fabric_graph_id and is not validated.
    """
    azure = profile.azure
    workspace = setting(azure.fabric_workspace_id, "fabric_workspace_id")
    graph_id = setting(azure.fabric_graph_id, "fabric_graph_id")
    source = deps.get("source")
    if source is None:
        raise ConfigurationError("The Fabric graph provider needs the source connector")
    client = deps.get("gql_client")
    if client is None:
        endpoint = deps.get("gql_endpoint") or default_endpoint(workspace, graph_id)
        client = HttpGqlClient(endpoint, credential(deps))
    return FabricGraphProvider(client, as_of=source.as_of)
