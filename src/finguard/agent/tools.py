"""Read-only investigation tools with schema-validated arguments.

Every tool is read-only and returns evidence drafts. Untrusted text (memos, device labels,
payee names, occupation, policy text) is sanitised at this boundary. The registry refuses to
hold a tool that is not read-only, so no write capability can be added by accident.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from finguard.controls.sanitize import MAX_TEXT, age_band, mask_name, sanitize_untrusted
from finguard.domain.models import (
    Direction,
    EvidenceKind,
    GraphFinding,
    GraphNode,
    GraphView,
    PolicyPassage,
    Scalar,
    SignalResult,
)
from finguard.errors import ConfigurationError, InvestigationError
from finguard.evidence.store import EvidenceDraft
from finguard.ports import GraphProvider, KnowledgeIndex, SignalService, SourceConnector
from finguard.signals.features import DEFAULT_REVIEW_THRESHOLD, compute_features

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]

MAX_NESTING = 4
MAX_FINDING_TEXT = 400
# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,64}\Z")
_DOC_ID = re.compile(r"^[A-Za-z0-9_.-]{1,40}\Z")
_VERSION = re.compile(r"^[A-Za-z0-9_.+-]{1,32}\Z")
_PASSAGE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,40}#[A-Za-z0-9]{1,8}\Z")


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AlertArgs(_Args):
    alert_id: Identifier


class AccountArgs(_Args):
    account_id: Identifier


class NeighborhoodArgs(_Args):
    account_id: Identifier
    hops: int = Field(2, ge=1, le=3)


class FlowArgs(_Args):
    account_id: Identifier
    max_hops: int = Field(3, ge=1, le=4)


class PolicySearchArgs(_Args):
    query: str = Field(min_length=3, max_length=200)
    k: int = Field(3, ge=1, le=8)
    doc_types: list[Identifier] | None = None
    doc_ids: list[Identifier] | None = None


class PassageArgs(_Args):
    passage_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,40}#[A-Za-z0-9]{1,8}$")


@dataclass
class ToolContext:
    source: SourceConnector
    signals: SignalService
    graph: GraphProvider
    knowledge: KnowledgeIndex
    as_of: datetime
    review_threshold: float = DEFAULT_REVIEW_THRESHOLD


@dataclass
class ToolOutput:
    drafts: list[EvidenceDraft]
    signals: list[SignalResult] = field(default_factory=list)
    graph: GraphView | None = None
    graph_findings: list[GraphFinding] = field(default_factory=list)
    passages: list[PolicyPassage] = field(default_factory=list)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[[ToolContext, Any], ToolOutput]
    read_only: bool = True


class _Cleaner:
    """Sanitises untrusted values and accumulates flags for the evidence record."""

    def __init__(self) -> None:
        self.flags: list[str] = []

    def text(self, key: str, value: str | None, *, max_len: int = MAX_TEXT) -> str:
        result = sanitize_untrusted(value, max_len=max_len)
        self.flags.extend(f"{key}:{flag}" for flag in result.flags)
        return result.text

    def value(self, key: str, value: Any, depth: int = 0) -> Any:
        """Sanitise every string inside a nested value. Keys must be plain identifiers."""
        if isinstance(value, str):
            return self.text(key, value)
        if isinstance(value, dict):
            if depth >= MAX_NESTING:
                self.flags.append(f"{key}:too_deeply_nested")
                return {}
            out: dict[str, Any] = {}
            for name, item in value.items():
                if isinstance(name, str) and _KEY.match(name):
                    out[name] = self.value(f"{key}.{name}", item, depth + 1)
                else:
                    self.flags.append(f"{key}:invalid_key")
            return out
        if isinstance(value, list | tuple):
            if depth >= MAX_NESTING:
                self.flags.append(f"{key}:too_deeply_nested")
                return []
            return [self.value(key, item, depth + 1) for item in value]
        return value

    def scalars(self, key: str, values: dict[str, Scalar]) -> dict[str, Scalar]:
        return self.value(key, values)


def _clean_view(view: GraphView, cleaner: _Cleaner) -> GraphView:
    nodes = [
        GraphNode(
            node_id=n.node_id,
            node_type=n.node_type,
            label=cleaner.text("label", n.label),
            attrs=cleaner.scalars("node_attr", n.attrs),
        )
        for n in view.nodes
    ]
    edges = [
        e.model_copy(update={"attrs": cleaner.scalars("edge_attr", e.attrs)}) for e in view.edges
    ]
    return view.model_copy(update={"nodes": nodes, "edges": edges})


def _clean_finding(finding: GraphFinding, cleaner: _Cleaner) -> GraphFinding:
    return finding.model_copy(
        update={
            "title": cleaner.text("finding_title", finding.title, max_len=MAX_FINDING_TEXT),
            "description": cleaner.text(
                "finding_description", finding.description, max_len=MAX_FINDING_TEXT
            ),
            "node_ids": cleaner.value("finding_node", list(finding.node_ids)),
            "metrics": cleaner.scalars("finding_metric", finding.metrics),
            "details": cleaner.value("finding_detail", list(finding.details)),
        }
    )


def _clean_passage(passage: PolicyPassage, cleaner: _Cleaner) -> PolicyPassage:
    """Sanitise passage text and metadata. Malformed identifiers are refused, never repaired."""
    identifiers = {
        "passage_id": (passage.passage_id, _PASSAGE_ID),
        "doc_id": (passage.doc_id, _DOC_ID),
        "pack": (passage.pack, _DOC_ID),
        "version": (passage.version, _VERSION),
        "doc_type": (passage.doc_type, _DOC_ID),
    }
    for name, (value, pattern) in identifiers.items():
        if not pattern.match(value):
            raise InvestigationError(f"The policy source returned a malformed {name}")
    return passage.model_copy(
        update={
            "text": cleaner.text("policy_text", passage.text),
            "title": cleaner.text("policy_title", passage.title),
            "section": cleaner.text("policy_section", passage.section),
            "references": [cleaner.text("policy_reference", r) for r in passage.references],
        }
    )


def _alert_context(ctx: ToolContext, args: AlertArgs) -> ToolOutput:
    alert = ctx.source.get_alert(args.alert_id)
    acct = ctx.source.get_account(alert.account_id)
    age_days = round((ctx.as_of - acct.opened_at).total_seconds() / 86400.0, 1)
    cleaner = _Cleaner()
    content = {
        "alert": {
            "alert_id": alert.alert_id,
            "account_id": alert.account_id,
            "created_at": alert.created_at.isoformat(),
            "trigger_code": cleaner.text("trigger_code", alert.trigger_code),
            "trigger_score": alert.trigger_score,
            "typology_hint": cleaner.text("typology_hint", alert.typology_hint),
            "status": alert.status.value,
        },
        "account": {
            "account_id": acct.account_id,
            "opened_at": acct.opened_at.isoformat(),
            "age_days": age_days,
            "status": acct.status.value,
            "product": cleaner.text("product", acct.product),
            "currency": cleaner.text("currency", acct.currency),
        },
    }
    draft = EvidenceDraft(
        kind=EvidenceKind.ALERT,
        title=f"Alert {alert.alert_id}",
        summary=(
            f"{content['alert']['trigger_code']} on {acct.account_id} "
            f"(monitoring score {alert.trigger_score:.2f})"
        ),
        source_system=ctx.source.name,
        content=content,
        refs=[alert.alert_id],
        flags=cleaner.flags,
    )
    return ToolOutput([draft])


def _customer_profile(ctx: ToolContext, args: AccountArgs) -> ToolOutput:
    acct = ctx.source.get_account(args.account_id)
    cust = ctx.source.get_customer(acct.customer_id)
    cleaner = _Cleaner()
    content = {
        "customer_id": cust.customer_id,
        "name_masked": mask_name(cust.name),
        "segment": cust.segment.value,
        "occupation": cleaner.text("occupation", cust.occupation),
        "age_band": age_band(cust.date_of_birth, ctx.as_of.date()),
        "country": cleaner.text("country", cust.country),
        "kyc_status": cust.kyc_status.value,
        "onboarded_on": cust.onboarded_on.isoformat(),
        "declared_monthly_income": cust.declared_monthly_income,
    }
    draft = EvidenceDraft(
        kind=EvidenceKind.CUSTOMER_PROFILE,
        title=f"Customer profile for {acct.account_id}",
        summary=f"{cust.segment.value}, KYC {cust.kyc_status.value}, minimised profile",
        source_system=ctx.source.name,
        content=content,
        refs=[cust.customer_id],
        flags=cleaner.flags,
    )
    return ToolOutput([draft])


def _counterparty_label(ctx: ToolContext, cp_type: str, cp_id: str, cleaner: _Cleaner) -> str:
    if cp_type == "beneficiary":
        return cleaner.text("display_name", ctx.source.get_beneficiary(cp_id).display_name)
    return cleaner.text("counterparty_label", cp_id)


def _top_counterparties(
    ctx: ToolContext, txns: list[Any], direction: Direction, cleaner: _Cleaner
) -> list[dict[str, Any]]:
    flows: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0])
    total = 0.0
    for t in txns:
        if t.direction != direction or t.counterparty_type.value == "external":
            continue
        entry = flows[(t.counterparty_type.value, t.counterparty_id)]
        entry[0] += t.amount
        entry[1] += 1
    total = sum(v[0] for v in flows.values())
    ranked = sorted(flows.items(), key=lambda kv: (-kv[1][0], kv[0]))[:5]
    return [
        {
            "counterparty_id": cleaner.text("counterparty_id", cp_id),
            "type": cp_type,
            "label": _counterparty_label(ctx, cp_type, cp_id, cleaner),
            "amount": round(amount, 2),
            "share": round(amount / total, 4) if total else 0.0,
            "count": int(count),
        }
        for (cp_type, cp_id), (amount, count) in ranked
    ]


def _transaction_summary(ctx: ToolContext, args: AccountArgs) -> ToolOutput:
    features = compute_features(
        ctx.source, args.account_id, ctx.as_of, review_threshold=ctx.review_threshold
    )
    txns = sorted(
        ctx.source.get_transactions(args.account_id, end=ctx.as_of), key=lambda t: (t.ts, t.txn_id)
    )
    cleaner = _Cleaner()
    largest = sorted(txns, key=lambda t: (-t.amount, t.txn_id))[:5]
    content = {
        "from": txns[0].ts.isoformat() if txns else None,
        "to": txns[-1].ts.isoformat() if txns else None,
        "inflow_total": features.inflow_total,
        "outflow_total": features.outflow_total,
        "inflow_count": features.inflow_count,
        "outflow_count": features.outflow_count,
        "unique_senders": features.unique_senders,
        "unique_receivers": features.unique_receivers,
        "pass_through_24h": features.pass_through_24h,
        "pass_through_72h": features.pass_through_72h,
        "median_dwell_hours": features.median_dwell_hours,
        "near_threshold_count": features.near_threshold_count,
        "review_threshold": features.review_threshold,
        "first_inflow_delay_days": features.first_inflow_delay_days,
        "top_receivers": _top_counterparties(ctx, txns, Direction.OUT, cleaner),
        "top_senders": _top_counterparties(ctx, txns, Direction.IN, cleaner),
        "largest_transactions": [
            {
                "txn_id": t.txn_id,
                "direction": t.direction.value,
                "amount": t.amount,
                "ts": t.ts.isoformat(),
                "counterparty_id": cleaner.text("counterparty_id", t.counterparty_id),
                "memo": cleaner.text("memo", t.memo),
            }
            for t in largest
        ],
    }
    draft = EvidenceDraft(
        kind=EvidenceKind.TRANSACTION_SUMMARY,
        title=f"Transaction summary for {args.account_id}",
        summary=(
            f"{features.inflow_count} inflows ({features.inflow_total:,.2f}) and "
            f"{features.outflow_count} outflows ({features.outflow_total:,.2f})"
        ),
        source_system=ctx.source.name,
        content=content,
        refs=[t.txn_id for t in largest],
        flags=cleaner.flags,
    )
    return ToolOutput([draft])


def _device_links(ctx: ToolContext, args: AccountArgs) -> ToolOutput:
    acct = ctx.source.get_account(args.account_id)
    cleaner = _Cleaner()
    devices = []
    for link in sorted(ctx.source.get_device_links(args.account_id), key=lambda li: li.device_id):
        device = ctx.source.get_device(link.device_id)
        others = [
            o.account_id
            for o in ctx.source.get_accounts_for_device(link.device_id)
            if o.account_id != args.account_id
        ]
        nearby = sum(
            1
            for o in others
            if abs((ctx.source.get_account(o).opened_at - acct.opened_at).days) <= 30
        )
        devices.append(
            {
                "device_id": device.device_id,
                "os_family": cleaner.text("os_family", device.os_family),
                "model_label": cleaner.text("model_label", device.model_label),
                "first_seen": link.first_seen.isoformat(),
                "last_seen": link.last_seen.isoformat(),
                "other_accounts": len(others),
                "other_accounts_opened_within_30d": nearby,
            }
        )
    content = {
        "devices": devices,
        "device_count": len(devices),
        "max_other_accounts": max((d["other_accounts"] for d in devices), default=0),
    }
    draft = EvidenceDraft(
        kind=EvidenceKind.DEVICE_LINKS,
        title=f"Devices used by {args.account_id}",
        summary=f"{len(devices)} device(s); most shared with {content['max_other_accounts']} other account(s)",
        source_system=ctx.source.name,
        content=content,
        refs=[d["device_id"] for d in devices],
        flags=cleaner.flags,
    )
    return ToolOutput([draft])


def _signal_checks(ctx: ToolContext, args: AccountArgs) -> ToolOutput:
    results = ctx.signals.score_account(args.account_id, ctx.as_of)
    drafts = [
        EvidenceDraft(
            kind=EvidenceKind.SIGNAL,
            title=r.name,
            summary=(
                f"{r.code}: score {r.score:.2f}, {'triggered' if r.triggered else 'not triggered'}"
            ),
            source_system=ctx.signals.name,
            content=r.model_dump(mode="json"),
            refs=[r.signal_id],
        )
        for r in results
    ]
    return ToolOutput(drafts, signals=results)


def _neighborhood(ctx: ToolContext, args: NeighborhoodArgs) -> ToolOutput:
    cleaner = _Cleaner()
    view = _clean_view(ctx.graph.neighborhood(args.account_id, args.hops), cleaner)
    draft = EvidenceDraft(
        kind=EvidenceKind.GRAPH,
        title=f"Relationship neighbourhood of {args.account_id}",
        summary=f"{len(view.nodes)} nodes and {len(view.edges)} edges within {args.hops} hops",
        source_system=ctx.graph.name,
        content=view.model_dump(mode="json"),
        refs=[view.center_id],
        flags=cleaner.flags,
    )
    return ToolOutput([draft], graph=view)


def _finding_output(ctx: ToolContext, findings: list[GraphFinding]) -> ToolOutput:
    """Sanitise every finding once so the evidence and the case artifact never differ."""
    drafts: list[EvidenceDraft] = []
    cleaned: list[GraphFinding] = []
    for finding in findings:
        cleaner = _Cleaner()
        clean = _clean_finding(finding, cleaner)
        drafts.append(
            EvidenceDraft(
                kind=EvidenceKind.GRAPH,
                title=clean.title,
                summary=clean.description,
                source_system=ctx.graph.name,
                content=clean.model_dump(mode="json"),
                refs=[clean.finding_id],
                flags=list(cleaner.flags),
            )
        )
        cleaned.append(clean)
    return ToolOutput(drafts, graph_findings=cleaned)


def _shared_attributes(ctx: ToolContext, args: AccountArgs) -> ToolOutput:
    findings = ctx.graph.shared_attributes(args.account_id)
    if findings:
        return _finding_output(ctx, findings)
    none = EvidenceDraft(
        kind=EvidenceKind.GRAPH,
        title="No shared devices or payees",
        summary="No other account shares a device or payee with the subject account.",
        source_system=ctx.graph.name,
        content={"kind": "shared_attributes_none", "subject_id": args.account_id, "count": 0},
        refs=[f"none:shared:{args.account_id}"],
    )
    return ToolOutput([none])


def _fund_flows(ctx: ToolContext, args: FlowArgs) -> ToolOutput:
    return _finding_output(ctx, [ctx.graph.fund_flows(args.account_id, args.max_hops)])


def _community(ctx: ToolContext, args: AccountArgs) -> ToolOutput:
    return _finding_output(ctx, ctx.graph.community(args.account_id))


def _policy_draft(ctx: ToolContext, clean: PolicyPassage) -> EvidenceDraft:
    return EvidenceDraft(
        kind=EvidenceKind.POLICY,
        title=f"{clean.passage_id}: {clean.section}",
        summary=clean.text[:160],
        source_system=ctx.knowledge.name,
        content={
            "passage_id": clean.passage_id,
            "doc_id": clean.doc_id,
            "doc_type": clean.doc_type,
            "title": clean.title,
            "section": clean.section,
            "text": clean.text,
            "pack": clean.pack,
            "version": clean.version,
            "references": clean.references,
            "content_hash": clean.content_hash,
        },
        refs=[clean.passage_id],
    )


def _policy_output(ctx: ToolContext, passages: list[PolicyPassage]) -> ToolOutput:
    """Sanitise every passage once so the evidence and the case artifact never differ."""
    drafts: list[EvidenceDraft] = []
    cleaned: list[PolicyPassage] = []
    for passage in passages:
        cleaner = _Cleaner()
        clean = _clean_passage(passage, cleaner)
        draft = _policy_draft(ctx, clean)
        draft.flags = list(cleaner.flags)
        drafts.append(draft)
        cleaned.append(clean)
    return ToolOutput(drafts, passages=cleaned)


def _policy_search(ctx: ToolContext, args: PolicySearchArgs) -> ToolOutput:
    passages = ctx.knowledge.search(
        args.query, k=args.k, doc_types=args.doc_types, doc_ids=args.doc_ids
    )
    return _policy_output(ctx, passages)


def _policy_passage(ctx: ToolContext, args: PassageArgs) -> ToolOutput:
    return _policy_output(ctx, [ctx.knowledge.get_passage(args.passage_id)])


DEFAULT_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("get_alert_context", "Fetch the alert and its account.", AlertArgs, _alert_context),
    ToolSpec(
        "get_customer_profile",
        "Fetch a minimised KYC profile for the account holder.",
        AccountArgs,
        _customer_profile,
    ),
    ToolSpec(
        "summarize_transactions",
        "Summarise inflows, outflows, pass-through and top counterparties.",
        AccountArgs,
        _transaction_summary,
    ),
    ToolSpec(
        "get_device_links",
        "List devices used by the account and how widely each is shared.",
        AccountArgs,
        _device_links,
    ),
    ToolSpec(
        "run_signal_checks",
        "Run the validated rules and the risk model for the account.",
        AccountArgs,
        _signal_checks,
    ),
    ToolSpec(
        "get_graph_neighborhood",
        "Return the relationship neighbourhood around the account.",
        NeighborhoodArgs,
        _neighborhood,
    ),
    ToolSpec(
        "get_shared_attributes",
        "Find devices and payees shared with other accounts.",
        AccountArgs,
        _shared_attributes,
    ),
    ToolSpec(
        "trace_fund_flows",
        "Trace material onward fund flows from the account.",
        FlowArgs,
        _fund_flows,
    ),
    ToolSpec(
        "get_community_metrics",
        "Describe the linked community around the account and any opening burst.",
        AccountArgs,
        _community,
    ),
    ToolSpec(
        "retrieve_policy",
        "Search policy and typology guidance.",
        PolicySearchArgs,
        _policy_search,
    ),
    ToolSpec(
        "get_policy_passage",
        "Fetch a policy passage by its identifier.",
        PassageArgs,
        _policy_passage,
    ),
)


class ToolRegistry:
    """Holds the available tools and validates arguments. Allow-listing is enforced per run."""

    def __init__(self, context: ToolContext, specs: Sequence[ToolSpec] | None = None) -> None:
        self.context = context
        self._specs = {s.name: s for s in (specs or DEFAULT_TOOLS)}
        writable = sorted(s.name for s in self._specs.values() if not s.read_only)
        if writable:
            raise ConfigurationError(
                f"Write-capable tools are not permitted: {', '.join(writable)}"
            )

    def names(self) -> frozenset[str]:
        return frozenset(self._specs)

    def spec(self, name: str) -> ToolSpec:
        return self._specs[name]

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": s.name,
                "description": s.description,
                "parameters": s.args_model.model_json_schema(),
            }
            for s in self._specs.values()
        ]

    def argument_names(self) -> frozenset[str]:
        """Every argument name any registered tool accepts."""
        return frozenset(name for s in self._specs.values() for name in s.args_model.model_fields)

    def parse(self, name: str, args: dict[str, Any]) -> BaseModel:
        """Validate arguments against the tool schema. Raises pydantic.ValidationError."""
        return self._specs[name].args_model.model_validate(args)

    def execute(self, name: str, parsed: BaseModel) -> ToolOutput:
        """Run the handler with validated arguments. Handler errors are not argument errors."""
        return self._specs[name].handler(self.context, parsed)

    def invoke(self, name: str, args: dict[str, Any]) -> tuple[ToolOutput, dict[str, Any]]:
        """Validate arguments and run the handler. Returns the output and validated arguments."""
        parsed = self.parse(name, args)
        return self.execute(name, parsed), parsed.model_dump()
