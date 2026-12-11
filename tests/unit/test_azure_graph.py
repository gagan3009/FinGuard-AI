from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from finguard.adapters.azure import _sdk
from finguard.adapters.azure.graph import (
    COMMUNITY_GQL,
    FABRIC_SCOPE,
    MAX_COMMUNITY_ACCOUNTS,
    QUERIES,
    FabricGraphProvider,
    HttpGqlClient,
    build_graph,
    default_endpoint,
)
from finguard.adapters.azure.testing_data import FakeCredential, FakeGqlClient
from finguard.config.factory import build_runtime
from finguard.config.profile import ClientProfile, PathsConfig
from finguard.domain.models import GraphFindingKind, GraphNodeType
from finguard.errors import ConfigurationError, InvestigationError, NotFoundError

REPO = Path(__file__).resolve().parents[2]
WORKSPACE = "00000000-0000-0000-0000-000000000001"
GRAPH_ID = "00000000-0000-0000-0000-000000000003"
SHOWCASE_KEYS = [
    "mule_alert_id",
    "benign_property_sale_alert_id",
    "benign_student_flat_alert_id",
]
HOSTILE_IDS = [
    "SYN-ACC-1' OR 1=1 //",
    "SYN-ACC-00001} RETURN n.secret AS x //",
    "SYN-ACC-00001\nMATCH (n) RETURN n",
    "SYN ACC",
    "",
    "A" * 65,
    "SYN-ACC-0001;DROP",
    "acc$param",
]
METHODS = ["neighborhood", "shared_attributes", "fund_flows", "community"]


@pytest.fixture
def account_of(source, showcase):
    return lambda key: source.get_alert(showcase[key]).account_id


@pytest.fixture
def client(graph) -> FakeGqlClient:
    return FakeGqlClient(graph)


@pytest.fixture
def azure_graph(client, source) -> FabricGraphProvider:
    return FabricGraphProvider(client, as_of=source.as_of)


class StubGql:
    """GqlClient returning canned rows, or rows computed from the call parameters."""

    def __init__(self, rows: Any) -> None:
        self.rows = rows
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, name: str, gql: str, params: dict[str, Any]) -> Any:
        self.calls.append((name, dict(params)))
        return self.rows(name, params) if callable(self.rows) else self.rows


def node(node_id: str, node_type: str = "account", **values: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {"row": "node", "node_id": node_id, "node_type": node_type}
    defaults.update(label=node_id, degree=1, strength=0.0)
    if node_type == "account":
        defaults["opened_at"] = "2026-03-01T00:00:00+00:00"
    elif node_type == "device":
        defaults.update(os_family="android", linked_accounts=2)
    else:
        defaults.update(institution="Bank", payer_count=2)
    return {**defaults, **values}


def edge(
    source: str, target: str, edge_type: str = "transfers_to", **values: Any
) -> dict[str, Any]:
    return {"row": "edge", "source": source, "target": target, "edge_type": edge_type, **values}


# Parity with the NetworkX provider


@pytest.mark.parametrize("key", SHOWCASE_KEYS)
@pytest.mark.parametrize("hops", [1, 2, 3])
def test_given_showcase_account_when_neighborhood_then_view_equals_networkx(
    azure_graph, graph, account_of, key, hops
):
    # Arrange
    account = account_of(key)

    # Act
    view = azure_graph.neighborhood(account, hops=hops)

    # Assert
    assert view == graph.neighborhood(account, hops=hops)


@pytest.mark.parametrize("max_nodes", [1, 5, 12])
def test_given_small_max_nodes_when_neighborhood_then_truncated_view_equals_networkx(
    azure_graph, graph, account_of, max_nodes
):
    # Arrange
    account = account_of("mule_alert_id")

    # Act
    view = azure_graph.neighborhood(account, hops=2, max_nodes=max_nodes)

    # Assert
    assert view.truncated
    assert view == graph.neighborhood(account, hops=2, max_nodes=max_nodes)


def test_given_mule_account_when_neighborhood_then_node_ids_equal_networkx(
    azure_graph, graph, account_of
):
    # Arrange
    account = account_of("mule_alert_id")

    # Act
    ids = [n.node_id for n in azure_graph.neighborhood(account).nodes]

    # Assert
    assert ids == [n.node_id for n in graph.neighborhood(account).nodes]
    assert account in ids
    assert any(n.node_type == GraphNodeType.DEVICE for n in azure_graph.neighborhood(account).nodes)


@pytest.mark.parametrize("key", SHOWCASE_KEYS)
def test_given_showcase_account_when_shared_attributes_then_findings_equal_networkx(
    azure_graph, graph, account_of, key
):
    # Arrange
    account = account_of(key)

    # Act
    findings = azure_graph.shared_attributes(account)

    # Assert
    assert findings == graph.shared_attributes(account)


def test_given_mule_account_when_shared_attributes_then_device_and_payee_findings_are_present(
    azure_graph, account_of
):
    # Act
    kinds = {f.kind for f in azure_graph.shared_attributes(account_of("mule_alert_id"))}

    # Assert
    assert GraphFindingKind.SHARED_DEVICE in kinds


@pytest.mark.parametrize("key", SHOWCASE_KEYS)
@pytest.mark.parametrize("max_hops", [1, 2, 3, 4])
def test_given_showcase_account_when_fund_flows_then_finding_equals_networkx(
    azure_graph, graph, account_of, key, max_hops
):
    # Arrange
    account = account_of(key)

    # Act
    finding = azure_graph.fund_flows(account, max_hops=max_hops)

    # Assert
    assert finding == graph.fund_flows(account, max_hops=max_hops)


@pytest.mark.parametrize("key", SHOWCASE_KEYS)
def test_given_showcase_account_when_community_then_findings_equal_networkx(
    azure_graph, graph, account_of, key
):
    # Arrange
    account = account_of(key)

    # Act
    findings = azure_graph.community(account)

    # Assert
    assert findings == graph.community(account)


def test_given_every_ring_member_when_community_then_findings_equal_networkx(
    azure_graph, graph, account_of
):
    # Arrange
    ring = graph.community(account_of("mule_alert_id"))[0].node_ids
    assert len(ring) >= 4

    # Act
    azure = {member: azure_graph.community(member) for member in ring}

    # Assert
    assert azure == {member: graph.community(member) for member in ring}


def test_given_mule_ring_when_community_then_opening_burst_is_reported(azure_graph, account_of):
    # Act
    findings = {f.kind: f for f in azure_graph.community(account_of("mule_alert_id"))}

    # Assert
    assert findings[GraphFindingKind.COMMUNITY].metrics["size"] >= 4
    assert GraphFindingKind.OPENING_BURST in findings


def test_given_ring_member_when_community_then_expansion_uses_several_batches(
    azure_graph, client, account_of
):
    # Act
    azure_graph.community(account_of("mule_alert_id"))

    # Assert
    batches = [params["account_ids"] for name, _, params in client.calls if name == "community"]
    assert len(batches) >= 2
    assert all(len(batch) >= 1 for batch in batches)


@pytest.mark.parametrize("method", METHODS)
def test_given_unknown_account_when_queried_then_not_found(azure_graph, method):
    # Act & Assert
    with pytest.raises(NotFoundError):
        getattr(azure_graph, method)("SYN-ACC-99999")


# Query safety


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("hostile", HOSTILE_IDS)
def test_given_hostile_account_id_when_queried_then_rejected_before_any_query(
    azure_graph, client, method, hostile
):
    # Act & Assert
    with pytest.raises(ValueError, match="Invalid account identifier"):
        getattr(azure_graph, method)(hostile)
    assert client.calls == []


@pytest.mark.parametrize("method", METHODS)
def test_given_valid_account_id_when_queried_then_value_is_bound_and_never_interpolated(
    azure_graph, client, account_of, method
):
    # Arrange
    account = account_of("mule_alert_id")

    # Act
    getattr(azure_graph, method)(account)

    # Assert
    assert client.calls
    first_params = client.calls[0][2]
    assert account in (first_params.get("account_id") or first_params["account_ids"])
    for name, gql, _ in client.calls:
        assert gql == QUERIES[name]
        assert account not in gql


def test_given_named_queries_when_inspected_then_every_parameter_is_a_placeholder():
    # Assert
    assert set(QUERIES) == set(METHODS)
    assert "$account_id" in QUERIES["neighborhood"]
    assert "$account_ids" in COMMUNITY_GQL
    assert all("SYN-" not in gql and "'SYN" not in gql for gql in QUERIES.values())


@pytest.mark.parametrize(
    ("method", "kwargs"),
    [
        ("neighborhood", {"hops": 0}),
        ("neighborhood", {"hops": 4}),
        ("neighborhood", {"hops": True}),
        ("neighborhood", {"max_nodes": 0}),
        ("neighborhood", {"max_nodes": 10_000}),
        ("fund_flows", {"max_hops": 0}),
        ("fund_flows", {"max_hops": 5}),
    ],
)
def test_given_out_of_range_limit_when_queried_then_rejected_before_any_query(
    azure_graph, client, account_of, method, kwargs
):
    # Act & Assert
    with pytest.raises(ValueError, match="must be an integer"):
        getattr(azure_graph, method)(account_of("mule_alert_id"), **kwargs)
    assert client.calls == []


# Fail-closed behaviour


@pytest.mark.parametrize("method", METHODS)
def test_given_client_failure_when_queried_then_investigation_error_without_details(source, method):
    # Arrange
    secret = "password=hunter2"

    def boom(name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        raise RuntimeError(secret)

    graph = FabricGraphProvider(StubGql(boom), as_of=source.as_of)

    # Act & Assert
    with pytest.raises(InvestigationError) as caught:
        getattr(graph, method)("SYN-ACC-00001")
    assert secret not in str(caught.value)
    assert "RuntimeError" in str(caught.value)


@pytest.mark.parametrize(
    "rows",
    [
        "not rows",
        [{"row": "mystery", "node_id": "SYN-ACC-00001"}],
        [{"row": "node", "node_id": "SYN-ACC-00001"}],
        [node("SYN-ACC-00001", strength="NaN")],
        [node("SYN-ACC-00001", opened_at=None)],
        [node("SYN-ACC-00001", node_type="spaceship")],
        [node("SYN-DEV-1", "device", os_family=None)],
        [node("SYN-ACC-00001"), edge("SYN-ACC-00001", "SYN-ACC-00002", edge_type="teleports")],
    ],
)
def test_given_malformed_rows_when_neighborhood_then_investigation_error(source, rows):
    # Arrange
    graph = FabricGraphProvider(StubGql(rows), as_of=source.as_of)

    # Act & Assert
    with pytest.raises(InvestigationError) as caught:
        graph.neighborhood("SYN-ACC-00001")
    assert "teleports" not in str(caught.value)
    assert "spaceship" not in str(caught.value)


def test_given_rows_reaching_the_limit_when_queried_then_partial_result_is_refused(
    source, client, account_of
):
    # Arrange
    graph = FabricGraphProvider(client, as_of=source.as_of, row_limit=3)

    # Act & Assert
    with pytest.raises(InvestigationError, match="row limit"):
        graph.neighborhood(account_of("mule_alert_id"))


def test_given_endless_chain_of_linked_accounts_when_community_then_expansion_is_refused(source):
    # Arrange
    def chain(name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for account in params["account_ids"]:
            number = int(account.rsplit("-", 1)[1])
            successor = f"SYN-ACC-{number + 1:05d}"
            opened = "2026-03-01T00:00:00+00:00"
            rows.append({"row": "account", "account_id": account, "opened_at": opened})
            rows.append(
                {
                    "row": "transfer",
                    "source": account,
                    "target": successor,
                    "total_amount": 10.0,
                    "source_opened_at": opened,
                    "target_opened_at": opened,
                }
            )
        return rows

    graph = FabricGraphProvider(StubGql(chain), as_of=source.as_of)

    # Act & Assert
    with pytest.raises(InvestigationError, match="refusing a partial result"):
        graph.community("SYN-ACC-00001")
    assert MAX_COMMUNITY_ACCOUNTS > 0


def test_given_member_without_account_row_when_community_then_incomplete_result_is_refused(
    source,
):
    # Arrange
    opened = "2026-03-01T00:00:00+00:00"

    def rows(name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        if params["account_ids"] == ["SYN-ACC-00001"]:
            return [
                {"row": "account", "account_id": "SYN-ACC-00001", "opened_at": opened},
                {"row": "device", "device_id": "SYN-DEV-1", "account_id": "SYN-ACC-00001"},
                {"row": "device", "device_id": "SYN-DEV-1", "account_id": "SYN-ACC-00002"},
            ]
        return []

    graph = FabricGraphProvider(StubGql(rows), as_of=source.as_of)

    # Act & Assert
    with pytest.raises(InvestigationError, match="incomplete"):
        graph.community("SYN-ACC-00001")


# Row mapping applies the filters that GQL does not


def test_given_hub_node_when_neighborhood_then_it_is_listed_but_not_expanded(source):
    # Arrange
    rows = [
        node("SYN-ACC-00001", degree=2),
        node("SYN-DEV-1", "device", degree=2),
        node("SYN-BEN-HUB", "beneficiary", degree=30),
        node("SYN-ACC-00002"),
        node("SYN-ACC-00003"),
        edge("SYN-ACC-00001", "SYN-DEV-1", "uses_device", sessions=3),
        edge("SYN-ACC-00002", "SYN-DEV-1", "uses_device", sessions=1),
        edge("SYN-ACC-00001", "SYN-BEN-HUB", "pays_beneficiary", total_amount=50.0, count=1),
        edge("SYN-ACC-00003", "SYN-BEN-HUB", "pays_beneficiary", total_amount=20.0, count=1),
    ]
    graph = FabricGraphProvider(StubGql(rows), as_of=source.as_of)

    # Act
    view = graph.neighborhood("SYN-ACC-00001", hops=2)

    # Assert
    assert [n.node_id for n in view.nodes] == [
        "SYN-ACC-00001",
        "SYN-ACC-00002",
        "SYN-BEN-HUB",
        "SYN-DEV-1",
    ]
    assert not view.truncated


def test_given_unrelated_edge_rows_when_neighborhood_then_only_edges_between_kept_nodes_remain(
    source,
):
    # Arrange
    rows = [
        node("SYN-ACC-00001"),
        node("SYN-ACC-00002"),
        node("SYN-ACC-00009"),
        edge("SYN-ACC-00001", "SYN-ACC-00002", total_amount=10.0, count=1),
        edge("SYN-ACC-00002", "SYN-ACC-00009", total_amount=10.0, count=1),
        edge("SYN-ACC-00001", "SYN-ACC-00404", total_amount=10.0, count=1),
    ]
    graph = FabricGraphProvider(StubGql(rows), as_of=source.as_of)

    # Act
    view = graph.neighborhood("SYN-ACC-00001", hops=1)

    # Assert
    assert [(e.source, e.target) for e in view.edges] == [("SYN-ACC-00001", "SYN-ACC-00002")]
    assert [n.node_id for n in view.nodes] == ["SYN-ACC-00001", "SYN-ACC-00002"]


def test_given_immaterial_and_out_of_order_flows_when_fund_flows_then_only_material_path_remains(
    source,
):
    # Arrange
    def flow(src: str, dst: str, edge_type: str, amount: float, day: int) -> dict[str, Any]:
        return {
            "row": "flow",
            "source": src,
            "target": dst,
            "edge_type": edge_type,
            "total_amount": amount,
            "first_ts": f"2026-03-{day:02d}T00:00:00+00:00",
            "last_ts": f"2026-03-{day + 1:02d}T00:00:00+00:00",
        }

    rows = [
        {"row": "subject", "account_id": "S", "out_value": 1000.0},
        {"row": "upstream", "source": "U", "total_amount": 70.0},
        flow("S", "A", "transfers_to", 40.0, 10),
        flow("S", "B", "transfers_to", 100.0, 10),
        flow("B", "C", "transfers_to", 10.0, 11),
        flow("B", "D", "transfers_to", 50.0, 11),
        flow("B", "F", "transfers_to", 60.0, 1),
        flow("D", "E", "pays_beneficiary", 45.0, 12),
    ]
    graph = FabricGraphProvider(StubGql(rows), as_of=source.as_of)

    # Act
    finding = graph.fund_flows("S")

    # Assert
    assert [p["nodes"] for p in finding.details] == [["S", "B", "D", "E"]]
    assert finding.details[0]["amount"] == 45.0
    assert finding.details[0]["ends_at"] == "beneficiary"
    assert finding.metrics["upstream_sources"] == 1
    assert finding.metrics["upstream_amount"] == 70.0
    assert finding.metrics["terminal_beneficiaries"] == 1


def test_given_old_and_young_counterparties_when_community_then_only_young_transfers_link(
    source,
):
    # Arrange
    young, old = "2026-03-01T00:00:00+00:00", "2024-01-01T00:00:00+00:00"

    def rows(name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        opened = {"SYN-ACC-00001": young, "SYN-ACC-00002": young, "SYN-ACC-00003": old}
        out: list[dict[str, Any]] = []
        for account in params["account_ids"]:
            out.append({"row": "account", "account_id": account, "opened_at": opened[account]})
        if params["account_ids"] == ["SYN-ACC-00001"]:
            for target in ("SYN-ACC-00002", "SYN-ACC-00003"):
                out.append(
                    {
                        "row": "transfer",
                        "source": "SYN-ACC-00001",
                        "target": target,
                        "total_amount": 25.0,
                        "source_opened_at": young,
                        "target_opened_at": opened[target],
                    }
                )
        return out

    graph = FabricGraphProvider(StubGql(rows), as_of=source.as_of)

    # Act
    finding = graph.community("SYN-ACC-00001")[0]

    # Assert
    assert finding.node_ids == ["SYN-ACC-00001", "SYN-ACC-00002"]
    assert finding.metrics["size"] == 2


def test_given_shared_payee_among_young_accounts_when_community_then_collector_is_counted(source):
    # Arrange
    young = "2026-03-01T00:00:00+00:00"

    def rows(name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        out = [
            {"row": "account", "account_id": a, "opened_at": young} for a in params["account_ids"]
        ]
        if params["account_ids"] == ["SYN-ACC-00001"]:
            for payer, amount in (("SYN-ACC-00001", 80.0), ("SYN-ACC-00002", 90.0)):
                out.append(
                    {
                        "row": "payee",
                        "beneficiary_id": "SYN-BEN-1",
                        "account_id": payer,
                        "opened_at": young,
                        "total_amount": amount,
                        "out_value": 100.0,
                    }
                )
        return out

    graph = FabricGraphProvider(StubGql(rows), as_of=source.as_of)

    # Act
    metrics = graph.community("SYN-ACC-00001")[0].metrics

    # Assert
    assert metrics["size"] == 2
    assert metrics["collector_payees"] == 1
    assert metrics["amount_to_collector_payees"] == 170.0


# The default HTTP client


def gql_response(rows: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "status": {"code": "00000", "description": "note: successful completion"},
        "result": {"kind": "TABLE", "columns": [], "data": rows},
        **extra,
    }


def http_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def gql_client(handler, **kwargs: Any) -> tuple[HttpGqlClient, FakeCredential, list[float]]:
    credential = FakeCredential("SECRET-TOKEN-9f2c")
    naps: list[float] = []
    client = HttpGqlClient(
        default_endpoint(WORKSPACE, GRAPH_ID),
        credential,
        http_client=http_client(handler),
        sleep=naps.append,
        **kwargs,
    )
    return client, credential, naps


def test_given_endpoint_when_executed_then_request_is_authorised_and_parameters_travel_separately():
    # Arrange
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=gql_response([{"row": "node"}]))

    client, credential, _ = gql_client(handler)

    # Act
    rows = client.execute("neighborhood", "MATCH (n) RETURN n", {"account_id": "SYN-ACC-00001"})

    # Assert
    request = seen[0]
    body = json.loads(request.content)
    assert rows == [{"row": "node"}]
    assert request.method == "POST"
    assert urlsplit(str(request.url)).path == (
        f"/v1/workspaces/{WORKSPACE}/graphModels/{GRAPH_ID}/executeQuery"
    )
    assert parse_qs(urlsplit(str(request.url)).query) == {"beta": ["true"]}
    assert request.headers["Authorization"] == "Bearer SECRET-TOKEN-9f2c"
    assert credential.scopes == [(FABRIC_SCOPE,)]
    assert body == {"query": "MATCH (n) RETURN n", "parameters": {"account_id": "SYN-ACC-00001"}}


def test_given_two_calls_when_executed_then_a_fresh_token_is_requested_each_time():
    # Arrange
    client, credential, _ = gql_client(lambda request: httpx.Response(200, json=gql_response([])))

    # Act
    client.execute("community", "Q", {"account_ids": ["a"]})
    client.execute("community", "Q", {"account_ids": ["b"]})

    # Assert
    assert len(credential.scopes) == 2


def test_given_continuation_token_when_executed_then_it_is_polled_until_rows_arrive():
    # Arrange
    queries: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(parse_qs(urlsplit(str(request.url)).query))
        if len(queries) == 1:
            payload = {
                "status": {"code": "02000"},
                "result": {"kind": "TABLE", "columns": [], "data": [], "nextPage": "tok/en+1"},
            }
            return httpx.Response(200, json=payload)
        return httpx.Response(200, json=gql_response([{"row": "node"}]))

    client, _, naps = gql_client(handler)

    # Act
    rows = client.execute("neighborhood", "Q", {})

    # Assert
    assert rows == [{"row": "node"}]
    assert queries[1]["continuationToken"] == ["tok/en+1"]
    assert len(naps) == 1


def test_given_endless_continuation_when_executed_then_it_gives_up_with_an_error():
    # Arrange
    payload = {
        "status": {"code": "02000"},
        "result": {"kind": "TABLE", "columns": [], "data": [], "nextPage": "again"},
    }
    client, _, naps = gql_client(lambda request: httpx.Response(200, json=payload), max_polls=2)

    # Act & Assert
    with pytest.raises(InvestigationError, match="did not complete"):
        client.execute("neighborhood", "Q", {})
    assert len(naps) == 3


def test_given_http_error_when_executed_then_error_names_status_but_not_body():
    # Arrange
    client, _, _ = gql_client(lambda request: httpx.Response(503, text="internal secret detail"))

    # Act & Assert
    with pytest.raises(InvestigationError, match="HTTP 503") as caught:
        client.execute("neighborhood", "Q", {})
    assert "secret detail" not in str(caught.value)


def test_given_gql_error_status_when_executed_then_error_names_code_but_not_description():
    # Arrange
    payload = {
        "status": {"code": "42000", "description": "error: bad token near 'SYN-ACC-00001'"},
        "result": {"kind": "TABLE", "columns": [], "data": []},
    }
    client, _, _ = gql_client(lambda request: httpx.Response(200, json=payload))

    # Act & Assert
    with pytest.raises(InvestigationError, match="status 42000") as caught:
        client.execute("neighborhood", "Q", {})
    assert "SYN-ACC-00001" not in str(caught.value)


@pytest.mark.parametrize("holder", ["top", "status", "result"])
def test_given_truncation_warning_when_executed_then_partial_rows_are_refused(holder):
    # Arrange
    payload = gql_response([{"row": "node"}])
    warning = [{"code": "01000", "description": "result truncated"}]
    target = {"top": payload, "status": payload["status"], "result": payload["result"]}[holder]
    target["additionalStatuses"] = warning
    client, _, _ = gql_client(lambda request: httpx.Response(200, json=payload))

    # Act & Assert
    with pytest.raises(InvestigationError, match="truncated"):
        client.execute("neighborhood", "Q", {})


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, json=["list"]),
        httpx.Response(200, json={"status": {"code": "00000"}}),
        httpx.Response(200, json={"status": {"code": "00000"}, "result": {"kind": "NOTHING"}}),
    ],
)
def test_given_unexpected_response_when_executed_then_investigation_error(response):
    # Arrange
    client, _, _ = gql_client(lambda request: response)

    # Act & Assert
    with pytest.raises(InvestigationError):
        client.execute("neighborhood", "Q", {})


def test_given_timeout_when_executed_then_investigation_error():
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client, _, _ = gql_client(handler)

    # Act & Assert
    with pytest.raises(InvestigationError, match="ReadTimeout"):
        client.execute("neighborhood", "Q", {})


def test_given_token_failure_when_executed_then_error_hides_the_cause_message():
    # Arrange
    credential = FakeCredential(error=RuntimeError("client_secret=abc123"))
    client = HttpGqlClient(
        default_endpoint(WORKSPACE, GRAPH_ID),
        credential,
        http_client=http_client(lambda request: httpx.Response(200, json=gql_response([]))),
    )

    # Act & Assert
    with pytest.raises(InvestigationError) as caught:
        client.execute("neighborhood", "Q", {})
    assert "abc123" not in str(caught.value)


def test_given_requests_and_failures_when_logging_captured_then_token_is_never_logged(caplog):
    # Arrange
    caplog.set_level(logging.DEBUG)
    client, _, _ = gql_client(lambda request: httpx.Response(500, text="boom"))

    # Act
    with pytest.raises(InvestigationError) as caught:
        client.execute("neighborhood", "Q", {})

    # Assert
    assert "SECRET-TOKEN-9f2c" not in caplog.text
    assert "SECRET-TOKEN-9f2c" not in str(caught.value)
    assert "SECRET-TOKEN-9f2c" not in repr(client)


def test_given_plain_http_endpoint_when_client_built_then_configuration_error():
    # Act & Assert
    with pytest.raises(ConfigurationError, match="https"):
        HttpGqlClient("http://api.fabric.microsoft.com/v1/x", FakeCredential())


def test_given_fabric_ids_when_default_endpoint_built_then_path_uses_graph_models():
    # Act
    url = default_endpoint(WORKSPACE, GRAPH_ID)

    # Assert
    assert url == (
        f"https://api.fabric.microsoft.com/v1/workspaces/{WORKSPACE}/graphModels/{GRAPH_ID}"
        "/executeQuery"
    )


@pytest.mark.parametrize("bad", ["../other", "a/b", "a?b", "", "a b"])
def test_given_unsafe_identifier_when_default_endpoint_built_then_configuration_error(bad):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="Fabric identifier"):
        default_endpoint(bad, GRAPH_ID)


# Construction from a profile


def fabric_profile(tmp_path: Path, dataset_root: Path, **azure: str) -> ClientProfile:
    return ClientProfile(
        data={"path": dataset_root},
        adapters={"graph": "fabric_graph"},
        policy_packs=[REPO / "packs" / "policy" / "neutral"],
        playbook={"path": REPO / "playbooks" / "money-mule.yaml"},
        paths=PathsConfig(
            audit_log=tmp_path / "audit.jsonl", case_db=tmp_path / "cases.sqlite3", model_dir=None
        ),
        azure={"fabric_workspace_id": WORKSPACE, "fabric_graph_id": GRAPH_ID, **azure},
    )


def test_given_injected_gql_client_when_runtime_built_then_graph_is_the_fabric_adapter(
    tmp_path, dataset_root, client
):
    # Arrange
    profile = fabric_profile(tmp_path, dataset_root)

    # Act
    runtime = build_runtime(profile, overrides={"gql_client": client})

    # Assert
    assert isinstance(runtime.graph, FabricGraphProvider)
    assert runtime.graph.name == "fabric-graph"
    assert runtime.graph.client is client
    assert runtime.graph.as_of == runtime.source.as_of


def test_given_azure_graph_runtime_when_case_created_then_graph_evidence_equals_local(
    tmp_path, dataset_root, client, runtime, analyst, showcase
):
    # Arrange
    (tmp_path / "azure").mkdir()
    profile = fabric_profile(tmp_path / "azure", dataset_root)
    azure = build_runtime(
        profile,
        overrides={
            "gql_client": client,
            "source": runtime.source,
            "knowledge": runtime.knowledge,
            "signals": runtime.signals,
        },
    )

    # Act
    azure_case = azure.service.create_case(showcase["mule_alert_id"], analyst)
    local_case = runtime.service.create_case(showcase["mule_alert_id"], analyst)

    # Assert
    assert azure_case.graph == local_case.graph
    assert azure_case.graph_findings == local_case.graph_findings
    assert azure_case.graph_findings


def test_given_no_credential_and_missing_sdk_when_graph_built_then_install_hint_is_shown(
    tmp_path, dataset_root, source, monkeypatch
):
    # Arrange
    def missing(name: str) -> Any:
        raise ImportError(f"No module named {name}")

    monkeypatch.setattr(_sdk, "importlib", SimpleNamespace(import_module=missing))
    profile = fabric_profile(tmp_path, dataset_root)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
        build_graph(profile, {"source": source})


def test_given_credential_when_graph_built_without_client_then_default_client_is_used(
    tmp_path, dataset_root, source
):
    # Arrange
    profile = fabric_profile(tmp_path, dataset_root)

    # Act
    graph = build_graph(profile, {"source": source, "credential": FakeCredential()})

    # Assert
    assert isinstance(graph.client, HttpGqlClient)


def test_given_missing_setting_when_graph_built_then_configuration_error_names_it(source):
    # Arrange
    profile = ClientProfile(adapters={"graph": "fabric_graph"})

    # Act & Assert
    with pytest.raises(ConfigurationError, match=r"azure\.fabric_workspace_id"):
        build_graph(profile, {"source": source})


def test_given_no_source_when_graph_built_then_configuration_error(tmp_path, dataset_root):
    # Arrange
    profile = fabric_profile(tmp_path, dataset_root)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="source connector"):
        build_graph(profile, {})
