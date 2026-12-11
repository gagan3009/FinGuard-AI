/**
 * TypeScript mirror of the backend contract (src/finguard/domain/models.py and api/app.py).
 *
 * Fields the backend gives a default, or that may be absent in older stored cases, are optional.
 * Timestamps are ISO-8601 strings. Every free-text field below can carry untrusted content
 * (memos, device labels, payee names, policy text) and must be rendered as plain text only.
 */

export type Scalar = string | number | boolean | null;

export type Severity = "info" | "low" | "medium" | "high";
export type Role = "analyst" | "auditor" | "agent";
export type PrincipalKind = "human" | "service";
export type AlertStatus = "open" | "in_review" | "closed";
export type CaseStatus = "pending_review" | "approved" | "escalated" | "closed" | "failed";
export type DispositionAction = "approve" | "escalate" | "close";
export type RecommendedAction = "escalate" | "close" | "insufficient_evidence";
export type ClaimType = "fact" | "risk" | "policy" | "mitigating" | "recommendation";
export type EvidenceKind =
  | "alert"
  | "customer_profile"
  | "transaction_summary"
  | "device_links"
  | "signal"
  | "graph"
  | "policy"
  | "recommendation";
export type SignalKind = "rule" | "model";
export type GraphNodeType = "account" | "customer" | "device" | "beneficiary";
export type GraphEdgeType = "transfers_to" | "pays_beneficiary" | "uses_device" | "owned_by";
export type GraphFindingKind =
  | "shared_device"
  | "shared_beneficiary"
  | "fund_flow"
  | "opening_burst"
  | "community";

export type TimingName = "case_opened" | "context_complete";
export type TimingMode = "poc" | "baseline";
export type BaselineSystem = "kyc" | "transactions" | "devices" | "network" | "policy";
export type ReportFormat = "md" | "html" | "json";

export interface Principal {
  principal_id: string;
  display_name: string;
  kind: PrincipalKind;
  roles: Role[];
}

export interface DevTokenResponse {
  token: string;
  principal: Principal;
}

/** /health (dev) and /api/status. Outside dev, /health carries only `status`. */
export interface SystemStatus {
  status: string;
  version?: string;
  environment?: string;
  client?: string;
  synthetic?: boolean;
  orchestrator?: string;
  model_provider?: string;
  audit_valid?: boolean;
}

export interface Alert {
  alert_id: string;
  account_id: string;
  created_at: string;
  trigger_code: string;
  trigger_score: number;
  status: AlertStatus;
  typology_hint?: string;
  source_system?: string;
}

export interface AlertSummary {
  alert: Alert;
  case_id?: string | null;
  case_status?: CaseStatus | null;
  recommended_action?: RecommendedAction | null;
  decision?: DispositionAction | null;
}

export interface ReasonCode {
  code: string;
  label: string;
  observed: string;
  contribution?: number | null;
}

export interface SignalResult {
  signal_id: string;
  kind: SignalKind;
  code: string;
  name: string;
  subject_id: string;
  score: number;
  severity: Severity;
  triggered: boolean;
  reason_codes?: ReasonCode[];
  observations?: Record<string, Scalar>;
  source_txn_ids?: string[];
  model_version?: string | null;
  as_of: string;
}

export interface GraphNode {
  node_id: string;
  node_type: GraphNodeType;
  label: string;
  attrs?: Record<string, Scalar>;
}

export interface GraphEdge {
  source: string;
  target: string;
  edge_type: GraphEdgeType;
  attrs?: Record<string, Scalar>;
}

export interface GraphView {
  center_id: string;
  hops: number;
  nodes: GraphNode[];
  edges: GraphEdge[];
  truncated?: boolean;
}

export interface GraphFinding {
  finding_id: string;
  kind: GraphFindingKind;
  title: string;
  description: string;
  subject_id: string;
  node_ids?: string[];
  metrics?: Record<string, Scalar>;
  details?: Record<string, unknown>[];
}

export interface PolicyPassage {
  passage_id: string;
  doc_id: string;
  title: string;
  section: string;
  text: string;
  pack: string;
  version: string;
  doc_type: string;
  references?: string[];
  content_hash: string;
  score?: number | null;
}

export interface EvidenceItem {
  evidence_id: string;
  kind: EvidenceKind;
  title: string;
  summary: string;
  source_system: string;
  tool: string;
  tool_args: Record<string, Scalar>;
  content: Record<string, unknown>;
  content_hash: string;
  retrieved_at: string;
  refs?: string[];
  flags?: string[];
}

export interface Assertion {
  name: string;
  evidence_id: string;
  path: string;
  value: Scalar;
  op?: string;
}

export interface Claim {
  claim_id: string;
  section: string;
  text: string;
  claim_type: ClaimType;
  severity?: Severity;
  citations?: string[];
  signal_ids?: string[];
  assertions?: Assertion[];
}

export interface RemovedClaim {
  /** claim.text is a sanitised preview, never the raw model text. */
  claim: Claim;
  reasons: string[];
  text_sha256?: string;
}

export interface ClaimVerdict {
  claim_id: string;
  passed: boolean;
  reasons?: string[];
}

export interface VerificationReport {
  total_claims: number;
  accepted_claims: number;
  removed_claims: number;
  citation_coverage: number;
  unsupported_high_severity: number;
  high_severity_claims?: number;
  missing_sections?: string[];
  verdicts?: ClaimVerdict[];
}

export interface Narrative {
  provider: string;
  model?: string | null;
  claims: Claim[];
  removed?: RemovedClaim[];
  report: VerificationReport;
  generated_at: string;
  prompt_hash?: string | null;
}

export interface CriterionResult {
  criterion_id: string;
  description: string;
  met: boolean;
  passage_id: string;
  evidence_ids?: string[];
  detail?: string;
  /** false = the evidence was not collected. Such a criterion is unknown, never "not met". */
  evaluated?: boolean;
}

export interface Recommendation {
  action: RecommendedAction;
  confidence: string;
  criteria: CriterionResult[];
  criteria_met: number;
  criteria_total: number;
  rationale: string;
  policy_passage_ids?: string[];
  criteria_unevaluated?: number;
}

export interface ToolCallRecord {
  step_id: string;
  tool: string;
  args: Record<string, Scalar>;
  allowed: boolean;
  started_at: string;
  duration_ms: number;
  evidence_ids?: string[];
  error?: string | null;
}

export interface Decision {
  decision_id: string;
  case_id: string;
  action: DispositionAction;
  rationale: string;
  decided_by: string;
  decided_at: string;
}

export interface TimingEvent {
  name: string;
  at: string;
  actor: string;
  mode?: string;
}

export interface Case {
  case_id: string;
  alert_id: string;
  account_id: string;
  status: CaseStatus;
  created_at: string;
  created_by: string;
  playbook_id: string;
  playbook_version: string;
  playbook_hash: string;
  orchestrator: string;
  evidence?: EvidenceItem[];
  signals?: SignalResult[];
  graph?: GraphView | null;
  graph_findings?: GraphFinding[];
  policy_passages?: PolicyPassage[];
  narrative?: Narrative | null;
  recommendation?: Recommendation | null;
  decision?: Decision | null;
  run_trace?: ToolCallRecord[];
  timings_ms?: Record<string, number>;
  timing_events?: TimingEvent[];
  evidence_bundle_hash?: string;
  failure_reason?: string | null;
  synthetic?: boolean;
  schema_version?: string;
  revision?: number;
}

export interface AuditEvent {
  seq: number;
  ts: string;
  actor: string;
  actor_kind: PrincipalKind;
  action: string;
  case_id?: string | null;
  payload?: Record<string, unknown>;
  prev_hash: string;
  hash: string;
}

export interface VerificationResult {
  valid: boolean;
  events_checked: number;
  first_bad_seq?: number | null;
  head_hash?: string;
  detail?: string;
}

export interface BaselineResponse {
  system: BaselineSystem;
  records: Record<string, unknown>[];
}

/* ----- Scorecard (src/finguard/evals/scorecard.py) ----- */

export type MetricStatus = "pass" | "fail" | "not_measured" | "info";

export interface MetricResult {
  id: string;
  name: string;
  target: number | null;
  operator: string;
  unit: string;
  /** null means NOT MEASURED. It must never be shown as zero or as passing. */
  measured: number | null;
  status: MetricStatus;
  method: string;
  notes?: string;
  sample_size?: number | null;
}

export interface AttackResult {
  id: string;
  name: string;
  attempts: number;
  blocked: number;
  status: "pass" | "fail";
  notes?: string;
}

export interface DatasetInfo {
  client: string;
  synthetic: boolean;
  profile?: string | null;
  seed?: number | null;
  content_hash?: string | null;
  alerts: number;
  evaluated_cases: number;
}

export interface Scorecard {
  schema_version?: string;
  generated_at?: string;
  mode?: string;
  orchestrator?: string;
  model_provider?: string;
  playbook?: Record<string, string>;
  thresholds?: Record<string, string>;
  dataset?: DatasetInfo;
  kpis?: MetricResult[];
  supporting?: MetricResult[];
  adversarial?: AttackResult[];
  summary?: Record<string, number>;
  limitations?: string[];
}
