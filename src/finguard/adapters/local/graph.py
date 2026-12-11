"""GraphProvider backed by NetworkX over the local lakehouse tables.

Only named, read-only investigation queries are exposed. Hub nodes (a landlord paid by many
unrelated accounts) are not expanded, so shared infrastructure that is common and benign does
not merge unrelated accounts into one community.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

import networkx as nx

from finguard.adapters.local.source import LakehouseSource
from finguard.domain.canonical import short_hash
from finguard.domain.models import (
    CounterpartyType,
    Direction,
    GraphEdge,
    GraphEdgeType,
    GraphFinding,
    GraphFindingKind,
    GraphNode,
    GraphNodeType,
    GraphView,
)
from finguard.errors import NotFoundError

YOUNG_ACCOUNT_DAYS = 120
BURST_WINDOW_DAYS = 21
DEVICE_COMMUNITY_MAX_ACCOUNTS = 8
PAYEE_COMMUNITY_MAX_PAYERS = 12
PAYEE_COMMUNITY_MIN_SHARE = 0.40
FIRST_HOP_MIN_SHARE = 0.05
NEXT_HOP_MIN_RATIO = 0.20


def _finding_id(**identity: Any) -> str:
    return f"GF-{short_hash(identity, 10).upper()}"


class NetworkXGraphProvider:
    name = "local-networkx"

    def __init__(self, source: LakehouseSource, *, hub_cutoff: int = 15) -> None:
        snap = source.snapshot()
        self.as_of: datetime = source.as_of
        self.hub_cutoff = hub_cutoff
        self._accounts = {a.account_id: a for a in snap.accounts}
        self._devices = {d.device_id: d for d in snap.devices}
        self._beneficiaries = {b.beneficiary_id: b for b in snap.beneficiaries}
        self._g = nx.DiGraph()
        self._device_accounts: dict[str, list[str]] = defaultdict(list)
        self._payers: dict[str, list[str]] = defaultdict(list)
        self._out_value: dict[str, float] = defaultdict(float)
        self._build(snap)
        self._communities: dict[str, frozenset[str]] | None = None

    def _build(self, snap: Any) -> None:
        for acct in snap.accounts:
            self._g.add_node(acct.account_id, node_type=GraphNodeType.ACCOUNT)
        for dev in snap.devices:
            self._g.add_node(dev.device_id, node_type=GraphNodeType.DEVICE)
        for ben in snap.beneficiaries:
            self._g.add_node(ben.beneficiary_id, node_type=GraphNodeType.BENEFICIARY)
        for link in snap.device_links:
            self._g.add_edge(
                link.account_id,
                link.device_id,
                edge_type=GraphEdgeType.USES_DEVICE,
                first_seen=link.first_seen,
                last_seen=link.last_seen,
                sessions=link.sessions,
                total_amount=0.0,
            )
            self._device_accounts[link.device_id].append(link.account_id)
        flows: dict[tuple[str, str], dict[str, Any]] = {}
        for txn in snap.transactions:
            if txn.direction != Direction.OUT or txn.counterparty_type == CounterpartyType.EXTERNAL:
                continue
            kind = (
                GraphEdgeType.TRANSFERS_TO
                if txn.counterparty_type == CounterpartyType.ACCOUNT
                else GraphEdgeType.PAYS_BENEFICIARY
            )
            edge = flows.setdefault(
                (txn.account_id, txn.counterparty_id),
                {
                    "edge_type": kind,
                    "total_amount": 0.0,
                    "count": 0,
                    "first_ts": txn.ts,
                    "last_ts": txn.ts,
                },
            )
            edge["total_amount"] += txn.amount
            edge["count"] += 1
            edge["first_ts"] = min(edge["first_ts"], txn.ts)
            edge["last_ts"] = max(edge["last_ts"], txn.ts)
            self._out_value[txn.account_id] += txn.amount
        for (src, dst), attrs in flows.items():
            self._g.add_edge(src, dst, **attrs)
            if attrs["edge_type"] == GraphEdgeType.PAYS_BENEFICIARY:
                self._payers[dst].append(src)

    def _require(self, account_id: str) -> None:
        if account_id not in self._accounts:
            raise NotFoundError(f"Unknown account: {account_id}")

    def _age_days(self, account_id: str) -> float:
        return (self.as_of - self._accounts[account_id].opened_at).total_seconds() / 86400.0

    def _node(self, node_id: str, center: str) -> GraphNode:
        kind = self._g.nodes[node_id]["node_type"]
        attrs: dict[str, Any] = {"is_center": node_id == center}
        if kind == GraphNodeType.ACCOUNT:
            acct = self._accounts[node_id]
            attrs.update(
                opened_at=acct.opened_at.isoformat(), age_days=round(self._age_days(node_id), 1)
            )
            label = node_id
        elif kind == GraphNodeType.DEVICE:
            dev = self._devices[node_id]
            attrs.update(
                os_family=dev.os_family, linked_accounts=len(self._device_accounts[node_id])
            )
            label = dev.model_label
        else:
            ben = self._beneficiaries[node_id]
            attrs.update(institution=ben.institution, payer_count=len(self._payers[node_id]))
            label = ben.display_name
        return GraphNode(node_id=node_id, node_type=kind, label=label, attrs=attrs)

    @staticmethod
    def _edge(src: str, dst: str, data: dict[str, Any]) -> GraphEdge:
        attrs: dict[str, Any] = {}
        for key in ("total_amount", "count", "sessions"):
            if key in data and (key != "total_amount" or data[key]):
                attrs[key] = round(data[key], 2) if isinstance(data[key], float) else data[key]
        for key in ("first_ts", "last_ts", "first_seen", "last_seen"):
            if key in data:
                attrs[key] = data[key].isoformat()
        return GraphEdge(source=src, target=dst, edge_type=data["edge_type"], attrs=attrs)

    def neighborhood(self, account_id: str, hops: int = 2, max_nodes: int = 60) -> GraphView:
        self._require(account_id)
        und = self._g.to_undirected(as_view=True)
        dist = {account_id: 0}
        frontier = [account_id]
        for hop in range(1, hops + 1):
            nxt = []
            for node in frontier:
                if node != account_id and und.degree(node) > self.hub_cutoff:
                    continue
                for nbr in sorted(und.neighbors(node)):
                    if nbr not in dist:
                        dist[nbr] = hop
                        nxt.append(nbr)
            frontier = nxt

        def strength(node: str) -> float:
            total = 0.0
            for nbr in und.neighbors(node):
                data = self._g.get_edge_data(node, nbr) or self._g.get_edge_data(nbr, node) or {}
                total += (
                    float(data.get("total_amount", 0.0)) or float(data.get("sessions", 0)) * 10.0
                )
            return total

        ordered = sorted(dist, key=lambda n: (dist[n], -strength(n), n))
        truncated = len(ordered) > max_nodes
        keep = set(ordered[:max_nodes]) | {account_id}
        nodes = [self._node(n, account_id) for n in sorted(keep)]
        edges = [
            self._edge(u, v, data)
            for u, v, data in sorted(self._g.edges(data=True), key=lambda e: (e[0], e[1]))
            if u in keep and v in keep
        ]
        return GraphView(
            center_id=account_id, hops=hops, nodes=nodes, edges=edges, truncated=truncated
        )

    def shared_attributes(self, account_id: str) -> list[GraphFinding]:
        self._require(account_id)
        subject = self._accounts[account_id]
        findings: list[GraphFinding] = []
        for dev in sorted(n for n in self._g.successors(account_id) if n in self._devices):
            others = sorted(a for a in self._device_accounts[dev] if a != account_id)
            if not others:
                continue
            details = [
                {
                    "account_id": a,
                    "opened_at": self._accounts[a].opened_at.isoformat(),
                    "days_from_subject_opening": (
                        self._accounts[a].opened_at - subject.opened_at
                    ).days,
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
        for ben in sorted(n for n in self._g.successors(account_id) if n in self._beneficiaries):
            payers = sorted(p for p in self._payers[ben] if p != account_id)
            if not payers:
                continue
            edge = self._g[account_id][ben]
            recent = sum(1 for p in payers if self._accounts[p].opened_at >= cutoff)
            share = (
                edge["total_amount"] / self._out_value[account_id]
                if self._out_value[account_id]
                else 0.0
            )
            findings.append(
                GraphFinding(
                    finding_id=_finding_id(
                        kind="payee", subject=account_id, payee=ben, payers=payers
                    ),
                    kind=GraphFindingKind.SHARED_BENEFICIARY,
                    title=f"Payee {ben} also receives funds from {len(payers)} other account(s)",
                    description=(
                        f"The subject sent {edge['total_amount']:,.2f} to payee {ben}; "
                        f"{recent} of {len(payers)} other paying accounts opened in the "
                        "last 90 days."
                    ),
                    subject_id=account_id,
                    node_ids=[ben, *payers],
                    metrics={
                        "beneficiary_id": ben,
                        "other_payers": len(payers),
                        "new_payer_share": round(recent / len(payers), 4),
                        "subject_amount": round(edge["total_amount"], 2),
                        "share_of_subject_network_outflow": round(share, 4),
                    },
                    details=[
                        {"account_id": p, "opened_at": self._accounts[p].opened_at.isoformat()}
                        for p in payers
                    ],
                )
            )
        return findings

    def fund_flows(self, account_id: str, max_hops: int = 3) -> GraphFinding:
        self._require(account_id)
        upstream = [
            (u, d["total_amount"])
            for u, _, d in self._g.in_edges(account_id, data=True)
            if d["edge_type"] == GraphEdgeType.TRANSFERS_TO
        ]
        paths: list[dict[str, Any]] = []
        first_hop_floor = FIRST_HOP_MIN_SHARE * self._out_value[account_id]

        def material(data: dict[str, Any], edges: list[dict[str, Any]]) -> bool:
            if not edges:
                return data["total_amount"] >= first_hop_floor
            return data["total_amount"] >= NEXT_HOP_MIN_RATIO * edges[-1]["total_amount"]

        def walk(node: str, nodes: list[str], edges: list[dict[str, Any]]) -> None:
            extended = False
            for succ in sorted(self._g.successors(node)):
                data = self._g[node][succ]
                if data["edge_type"] == GraphEdgeType.USES_DEVICE or succ in nodes:
                    continue
                if not material(data, edges):
                    continue
                if edges and data["last_ts"] < edges[-1]["first_ts"]:
                    continue
                extended = True
                path_nodes, path_edges = [*nodes, succ], [*edges, data]
                ends_here = (
                    data["edge_type"] == GraphEdgeType.PAYS_BENEFICIARY
                    or len(path_edges) >= max_hops
                )
                if ends_here:
                    paths.append(self._path_record(path_nodes, path_edges))
                else:
                    walk(succ, path_nodes, path_edges)
            if not extended and len(nodes) > 1:
                paths.append(self._path_record(nodes, edges))

        walk(account_id, [account_id], [])
        paths.sort(key=lambda p: (-p["amount"], p["nodes"]))
        terminals = {
            p["nodes"][-1] for p in paths if p["ends_at"] == GraphNodeType.BENEFICIARY.value
        }
        metrics = {
            "upstream_sources": len(upstream),
            "upstream_amount": round(sum(a for _, a in upstream), 2),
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
    def _path_record(nodes: list[str], edges: list[dict[str, Any]]) -> dict[str, Any]:
        last = edges[-1]["edge_type"]
        return {
            "nodes": nodes,
            "hops": len(edges),
            "amount": round(min(e["total_amount"] for e in edges), 2),
            "ends_at": "beneficiary" if last == GraphEdgeType.PAYS_BENEFICIARY else "account",
        }

    def _build_communities(self) -> dict[str, frozenset[str]]:
        link_graph = nx.Graph()
        link_graph.add_nodes_from(self._accounts)
        young = {a for a in self._accounts if self._age_days(a) <= YOUNG_ACCOUNT_DAYS}
        for _, members in sorted(self._device_accounts.items()):
            if 2 <= len(members) <= DEVICE_COMMUNITY_MAX_ACCOUNTS:
                link_graph.add_edges_from((members[0], m) for m in members[1:])
        for ben, payers in self._payers.items():
            eligible = [
                p
                for p in payers
                if p in young
                and self._out_value[p] > 0
                and self._g[p][ben]["total_amount"] / self._out_value[p]
                >= PAYEE_COMMUNITY_MIN_SHARE
            ]
            if 2 <= len(eligible) <= PAYEE_COMMUNITY_MAX_PAYERS:
                link_graph.add_edges_from((eligible[0], m) for m in eligible[1:])
        for u, v, data in self._g.edges(data=True):
            if data["edge_type"] == GraphEdgeType.TRANSFERS_TO and u in young and v in young:
                link_graph.add_edge(u, v)
        result: dict[str, frozenset[str]] = {}
        for comp in nx.connected_components(link_graph):
            frozen = frozenset(comp)
            for acct in comp:
                result[acct] = frozen
        return result

    def community(self, account_id: str) -> list[GraphFinding]:
        self._require(account_id)
        if self._communities is None:
            self._communities = self._build_communities()
        members = sorted(self._communities[account_id])
        opened = sorted(self._accounts[m].opened_at for m in members)
        window = timedelta(days=BURST_WINDOW_DAYS)
        in_window = max(
            (sum(1 for o in opened if start <= o <= start + window) for start in opened), default=0
        )
        ages = sorted(self._age_days(m) for m in members)
        member_set = set(members)
        shared_devices = sum(
            1
            for dev, accts in self._device_accounts.items()
            if len(member_set.intersection(accts)) >= 2
        )
        collectors = {
            ben for ben, payers in self._payers.items() if len(member_set.intersection(payers)) >= 2
        }
        inflow_outside = sum(
            d["total_amount"]
            for u, v, d in self._g.edges(data=True)
            if d["edge_type"] == GraphEdgeType.TRANSFERS_TO
            and v in member_set
            and u not in member_set
        )
        to_collectors = sum(
            self._g[m][ben]["total_amount"]
            for ben in collectors
            for m in member_set
            if self._g.has_edge(m, ben)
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
                    {"account_id": m, "opened_at": self._accounts[m].opened_at.isoformat()}
                    for m in members[:12]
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
