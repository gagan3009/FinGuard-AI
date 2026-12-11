import type { Case, Decision, Principal, Recommendation } from "../api/types";

export const ANALYST: Principal = {
  principal_id: "analyst-1",
  display_name: "Alex Analyst (synthetic)",
  kind: "human",
  roles: ["analyst"],
};

export const AUDITOR: Principal = {
  principal_id: "auditor-1",
  display_name: "Avery Auditor (synthetic)",
  kind: "human",
  roles: ["auditor"],
};

export const AGENT: Principal = {
  principal_id: "agent-1",
  display_name: "FinGuard investigation agent",
  kind: "service",
  roles: ["agent"],
};

export function makeRecommendation(overrides: Partial<Recommendation> = {}): Recommendation {
  return {
    action: "escalate",
    confidence: "high",
    criteria: [],
    criteria_met: 0,
    criteria_total: 0,
    rationale: "Rule engine outcome.",
    ...overrides,
  };
}

export function makeDecision(overrides: Partial<Decision> = {}): Decision {
  return {
    decision_id: "DEC-1",
    case_id: "CASE-1",
    action: "escalate",
    rationale: "Escalating because the shared devices need a second look.",
    decided_by: "analyst-1",
    decided_at: "2026-01-02T03:04:05Z",
    ...overrides,
  };
}

export function makeCase(overrides: Partial<Case> = {}): Case {
  return {
    case_id: "CASE-1",
    alert_id: "ALR-1",
    account_id: "ACC-1",
    status: "pending_review",
    created_at: "2026-01-02T03:04:05Z",
    created_by: "agent-1",
    playbook_id: "money-mule-investigation",
    playbook_version: "1.0.0",
    playbook_hash: "abcdef0123456789",
    orchestrator: "scripted-playbook",
    evidence: [],
    signals: [],
    graph_findings: [],
    policy_passages: [],
    run_trace: [],
    recommendation: makeRecommendation(),
    ...overrides,
  };
}
