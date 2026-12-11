import type {
  CaseStatus,
  ClaimType,
  DispositionAction,
  RecommendedAction,
  Severity,
} from "../api/types";

export type Tone = "ok" | "warn" | "bad" | "info" | "muted";

export interface ChipSpec {
  label: string;
  tone: Tone;
  /** Decorative glyph; the label always carries the meaning, so colour is never the only cue. */
  glyph: string;
}

const GLYPH: Record<Tone, string> = { ok: "✓", warn: "!", bad: "✕", info: "•", muted: "–" };

function spec(label: string, tone: Tone): ChipSpec {
  return { label, tone, glyph: GLYPH[tone] };
}

export function caseStatusSpec(status: CaseStatus | null | undefined): ChipSpec {
  switch (status) {
    case "pending_review":
      return spec("Pending review", "info");
    case "approved":
      return spec("Approved", "ok");
    case "escalated":
      return spec("Escalated", "warn");
    case "closed":
      return spec("Closed", "muted");
    case "failed":
      return spec("Failed", "bad");
    default:
      return spec("No case yet", "muted");
  }
}

export function recommendationSpec(action: RecommendedAction | null | undefined): ChipSpec {
  switch (action) {
    case "escalate":
      return spec("Escalate", "warn");
    case "close":
      return spec("Close", "muted");
    case "insufficient_evidence":
      return spec("Insufficient evidence", "info");
    default:
      return spec("None", "muted");
  }
}

export function decisionSpec(action: DispositionAction | null | undefined): ChipSpec {
  switch (action) {
    case "approve":
      return spec("Approved", "ok");
    case "escalate":
      return spec("Escalated", "warn");
    case "close":
      return spec("Closed", "muted");
    default:
      return spec("Undecided", "muted");
  }
}

export function severitySpec(severity: Severity | undefined): ChipSpec {
  switch (severity) {
    case "high":
      return spec("High severity", "bad");
    case "medium":
      return spec("Medium severity", "warn");
    case "low":
      return spec("Low severity", "info");
    default:
      return spec("Info", "muted");
  }
}

export function claimTypeSpec(type: ClaimType): ChipSpec {
  switch (type) {
    case "risk":
      return spec("Risk", "warn");
    case "mitigating":
      return spec("Mitigating", "ok");
    case "policy":
      return spec("Policy", "info");
    case "recommendation":
      return spec("Recommendation", "info");
    default:
      return spec("Fact", "muted");
  }
}

export const DECISION_LABEL: Record<DispositionAction, string> = {
  approve: "Approve",
  escalate: "Escalate",
  close: "Close",
};

export const DECISION_HELP: Record<DispositionAction, string> = {
  approve: "Accept the advisory recommendation as the outcome of this case.",
  escalate: "Escalate the case for further investigation.",
  close: "Close the case with no escalation.",
};

export const DECISION_RESULT: Record<DispositionAction, CaseStatus> = {
  approve: "approved",
  escalate: "escalated",
  close: "closed",
};
