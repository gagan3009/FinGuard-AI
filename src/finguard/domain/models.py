"""Canonical domain model shared by every layer.

Entities mirror the source systems (customers, accounts, devices, transactions, alerts).
Evidence, claim and case types carry the provenance the investigation workflow relies on.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0.0"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]
Scalar = str | int | float | bool | None


class DomainModel(BaseModel):
    """Immutable, strict base for value objects."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class MutableModel(BaseModel):
    """Strict base for aggregates that change state over their lifetime."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Direction(StrEnum):
    IN = "in"
    OUT = "out"


class Channel(StrEnum):
    TRANSFER = "transfer"
    PAYROLL = "payroll"
    CARD = "card"
    CASH = "cash"
    P2P = "p2p"
    BILL = "bill"


class CounterpartyType(StrEnum):
    ACCOUNT = "account"
    BENEFICIARY = "beneficiary"
    EXTERNAL = "external"


class CustomerSegment(StrEnum):
    SALARIED = "salaried"
    STUDENT = "student"
    GIG_WORKER = "gig_worker"
    SMALL_BUSINESS = "small_business"
    RETIRED = "retired"
    YOUNG_ADULT = "young_adult"


class KycStatus(StrEnum):
    VERIFIED = "verified"
    PENDING = "pending"
    ENHANCED = "enhanced_due_diligence"


class AccountStatus(StrEnum):
    ACTIVE = "active"
    RESTRICTED = "restricted"
    CLOSED = "closed"


class AlertStatus(StrEnum):
    OPEN = "open"
    IN_REVIEW = "in_review"
    CLOSED = "closed"


class Severity(StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]


_SEVERITY_RANK = {Severity.INFO: 0, Severity.LOW: 1, Severity.MEDIUM: 2, Severity.HIGH: 3}


class SignalKind(StrEnum):
    RULE = "rule"
    MODEL = "model"


class EvidenceKind(StrEnum):
    ALERT = "alert"
    CUSTOMER_PROFILE = "customer_profile"
    TRANSACTION_SUMMARY = "transaction_summary"
    DEVICE_LINKS = "device_links"
    SIGNAL = "signal"
    GRAPH = "graph"
    POLICY = "policy"
    RECOMMENDATION = "recommendation"


class ClaimType(StrEnum):
    FACT = "fact"
    RISK = "risk"
    POLICY = "policy"
    MITIGATING = "mitigating"
    RECOMMENDATION = "recommendation"


class CaseStatus(StrEnum):
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    ESCALATED = "escalated"
    CLOSED = "closed"
    FAILED = "failed"


class DispositionAction(StrEnum):
    APPROVE = "approve"
    ESCALATE = "escalate"
    CLOSE = "close"


class RecommendedAction(StrEnum):
    ESCALATE = "escalate"
    CLOSE = "close"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class PrincipalKind(StrEnum):
    HUMAN = "human"
    SERVICE = "service"


class Role(StrEnum):
    ANALYST = "analyst"
    AUDITOR = "auditor"
    AGENT = "agent"


class GraphNodeType(StrEnum):
    ACCOUNT = "account"
    CUSTOMER = "customer"
    DEVICE = "device"
    BENEFICIARY = "beneficiary"


class GraphEdgeType(StrEnum):
    TRANSFERS_TO = "transfers_to"
    PAYS_BENEFICIARY = "pays_beneficiary"
    USES_DEVICE = "uses_device"
    OWNED_BY = "owned_by"


class GraphFindingKind(StrEnum):
    SHARED_DEVICE = "shared_device"
    SHARED_BENEFICIARY = "shared_beneficiary"
    FUND_FLOW = "fund_flow"
    OPENING_BURST = "opening_burst"
    COMMUNITY = "community"


class Customer(DomainModel):
    customer_id: str
    name: str
    segment: CustomerSegment
    country: str
    date_of_birth: date
    onboarded_on: date
    kyc_status: KycStatus
    occupation: str | None = None
    declared_monthly_income: float | None = None
    email: str
    phone: str


class Account(DomainModel):
    account_id: str
    customer_id: str
    opened_at: UtcDatetime
    status: AccountStatus = AccountStatus.ACTIVE
    product: str = "current"
    currency: str = "USD"


class Device(DomainModel):
    device_id: str
    fingerprint: str
    os_family: str
    model_label: str
    first_seen: UtcDatetime


class DeviceLink(DomainModel):
    account_id: str
    device_id: str
    first_seen: UtcDatetime
    last_seen: UtcDatetime
    sessions: int = 1


class Beneficiary(DomainModel):
    beneficiary_id: str
    display_name: str
    institution: str
    account_ref: str


class Transaction(DomainModel):
    txn_id: str
    account_id: str
    direction: Direction
    amount: float
    currency: str = "USD"
    ts: UtcDatetime
    channel: Channel
    counterparty_type: CounterpartyType
    counterparty_id: str
    memo: str = ""
    device_id: str | None = None


class Alert(DomainModel):
    alert_id: str
    account_id: str
    created_at: UtcDatetime
    trigger_code: str
    trigger_score: float
    status: AlertStatus = AlertStatus.OPEN
    typology_hint: str = "money_mule"
    source_system: str = "synthetic-monitoring"


class ReasonCode(DomainModel):
    code: str
    label: str
    observed: str
    contribution: float | None = None


class SignalResult(DomainModel):
    signal_id: str
    kind: SignalKind
    code: str
    name: str
    subject_id: str
    score: float
    severity: Severity
    triggered: bool
    reason_codes: list[ReasonCode] = Field(default_factory=list)
    observations: dict[str, Scalar] = Field(default_factory=dict)
    source_txn_ids: list[str] = Field(default_factory=list)
    model_version: str | None = None
    as_of: UtcDatetime


class GraphNode(DomainModel):
    node_id: str
    node_type: GraphNodeType
    label: str
    attrs: dict[str, Scalar] = Field(default_factory=dict)


class GraphEdge(DomainModel):
    source: str
    target: str
    edge_type: GraphEdgeType
    attrs: dict[str, Scalar] = Field(default_factory=dict)


class GraphView(DomainModel):
    center_id: str
    hops: int
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool = False


class GraphFinding(DomainModel):
    finding_id: str
    kind: GraphFindingKind
    title: str
    description: str
    subject_id: str
    node_ids: list[str] = Field(default_factory=list)
    metrics: dict[str, Scalar] = Field(default_factory=dict)
    details: list[dict[str, Any]] = Field(default_factory=list)


class PolicyPassage(DomainModel):
    passage_id: str
    doc_id: str
    title: str
    section: str
    text: str
    pack: str
    version: str
    doc_type: str
    references: list[str] = Field(default_factory=list)
    content_hash: str
    score: float | None = None


class EvidenceItem(DomainModel):
    evidence_id: str
    kind: EvidenceKind
    title: str
    summary: str
    source_system: str
    tool: str
    tool_args: dict[str, Scalar]
    content: dict[str, Any]
    content_hash: str
    retrieved_at: UtcDatetime
    refs: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)


class Assertion(DomainModel):
    """A machine-checkable statement about a value inside cited evidence."""

    name: str
    evidence_id: str
    path: str
    value: Scalar
    op: str = "eq"


class Claim(DomainModel):
    claim_id: str
    section: str
    text: str
    claim_type: ClaimType
    severity: Severity = Severity.INFO
    citations: list[str] = Field(default_factory=list)
    signal_ids: list[str] = Field(default_factory=list)
    assertions: list[Assertion] = Field(default_factory=list)


class NarrativeDraft(DomainModel):
    provider: str
    model: str | None = None
    claims: list[Claim]
    prompt_hash: str | None = None
    generated_at: UtcDatetime


class ClaimVerdict(DomainModel):
    claim_id: str
    passed: bool
    reasons: list[str] = Field(default_factory=list)


class RemovedClaim(DomainModel):
    """A claim the verifier removed. The text is a sanitised preview, never the raw model text.

    text_sha256 is the SHA-256 of the original UTF-8 text, so an investigator can match it
    against a suspected payload without the payload itself being stored.
    """

    claim: Claim
    reasons: list[str]
    text_sha256: str = ""


class VerificationReport(DomainModel):
    total_claims: int
    accepted_claims: int
    removed_claims: int
    citation_coverage: float
    unsupported_high_severity: int
    high_severity_claims: int = 0
    missing_sections: list[str] = Field(default_factory=list)
    verdicts: list[ClaimVerdict] = Field(default_factory=list)


class Narrative(DomainModel):
    provider: str
    model: str | None = None
    claims: list[Claim]
    removed: list[RemovedClaim] = Field(default_factory=list)
    report: VerificationReport
    generated_at: UtcDatetime
    prompt_hash: str | None = None


class CriterionResult(DomainModel):
    criterion_id: str
    description: str
    met: bool
    passage_id: str
    evidence_ids: list[str] = Field(default_factory=list)
    detail: str = ""
    # False when the evidence needed to judge the criterion was not collected. Such a criterion
    # is unknown, not unmet: absence of data must never read as absence of risk.
    evaluated: bool = True


class Recommendation(DomainModel):
    action: RecommendedAction
    confidence: str
    criteria: list[CriterionResult]
    criteria_met: int
    criteria_total: int
    rationale: str
    policy_passage_ids: list[str] = Field(default_factory=list)
    criteria_unevaluated: int = 0


class ToolCallRecord(DomainModel):
    step_id: str
    tool: str
    args: dict[str, Scalar]
    allowed: bool
    started_at: UtcDatetime
    duration_ms: float
    evidence_ids: list[str] = Field(default_factory=list)
    error: str | None = None


class Principal(DomainModel):
    principal_id: str
    display_name: str
    kind: PrincipalKind
    roles: list[Role]


class Decision(DomainModel):
    decision_id: str
    case_id: str
    action: DispositionAction
    rationale: str
    decided_by: str
    decided_at: UtcDatetime


class TimingEvent(DomainModel):
    name: str
    at: UtcDatetime
    actor: str
    mode: str = "poc"


class Case(MutableModel):
    case_id: str
    alert_id: str
    account_id: str
    status: CaseStatus
    created_at: UtcDatetime
    created_by: str
    playbook_id: str
    playbook_version: str
    playbook_hash: str
    orchestrator: str
    evidence: list[EvidenceItem] = Field(default_factory=list)
    signals: list[SignalResult] = Field(default_factory=list)
    graph: GraphView | None = None
    graph_findings: list[GraphFinding] = Field(default_factory=list)
    policy_passages: list[PolicyPassage] = Field(default_factory=list)
    narrative: Narrative | None = None
    recommendation: Recommendation | None = None
    decision: Decision | None = None
    run_trace: list[ToolCallRecord] = Field(default_factory=list)
    timings_ms: dict[str, float] = Field(default_factory=dict)
    timing_events: list[TimingEvent] = Field(default_factory=list)
    evidence_bundle_hash: str = ""
    failure_reason: str | None = None
    synthetic: bool = True
    schema_version: str = SCHEMA_VERSION
    # Optimistic-concurrency token owned by the case repository: 0 means "never saved", and each
    # successful save stores and sets revision + 1. A save from a stale copy raises ConflictError.
    revision: int = 0


class AuditEvent(DomainModel):
    seq: int
    ts: UtcDatetime
    actor: str
    actor_kind: PrincipalKind
    action: str
    case_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str
    hash: str


class VerificationResult(DomainModel):
    valid: bool
    events_checked: int
    first_bad_seq: int | None = None
    head_hash: str = ""
    detail: str = ""


class GroundTruth(DomainModel):
    """Evaluation-only label. The runtime source connector never exposes this type."""

    account_id: str
    role: str
    network_id: str | None = None
    is_mule: bool


class SectionSpec(DomainModel):
    """A narrative section the approved playbook requires."""

    key: str
    title: str
    guidance: str


class NarrativeRequest(DomainModel):
    """Everything a model provider needs to compose a case narrative."""

    case_id: str
    alert_id: str
    account_id: str
    playbook_id: str
    sections: list[SectionSpec]
    evidence: list[EvidenceItem]
    recommendation: Recommendation
    policy_map: dict[str, str] = Field(default_factory=dict)


class InvestigationResult(DomainModel):
    """Outcome of running one playbook for one alert, before verification."""

    evidence: list[EvidenceItem]
    signals: list[SignalResult]
    graph: GraphView | None
    graph_findings: list[GraphFinding]
    policy_passages: list[PolicyPassage]
    recommendation: Recommendation
    draft: NarrativeDraft
    run_trace: list[ToolCallRecord]
    timings_ms: dict[str, float]
    orchestrator: str
