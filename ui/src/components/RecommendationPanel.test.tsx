import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CriterionResult } from "../api/types";
import { makeRecommendation } from "../test/fixtures";
import { RecommendationPanel, criterionState, unevaluatedCount } from "./RecommendationPanel";

const criterion = (overrides: Partial<CriterionResult>): CriterionResult => ({
  criterion_id: "C1",
  description: "Rapid pass-through indicator is triggered",
  met: false,
  passage_id: "POL-1#C1",
  ...overrides,
});

describe("RecommendationPanel", () => {
  it("treats a criterion whose evidence was not collected as unknown, never as not met", () => {
    expect(criterionState(criterion({ met: false, evaluated: false }))).toBe("unknown");
    expect(criterionState(criterion({ met: false, evaluated: true }))).toBe("unmet");
    expect(criterionState(criterion({ met: true }))).toBe("met");
  });

  it("warns that missing data is not evidence of low risk", () => {
    const recommendation = makeRecommendation({
      action: "insufficient_evidence",
      criteria: [criterion({ evaluated: false }), criterion({ criterion_id: "C2", met: true })],
      criteria_met: 1,
      criteria_total: 2,
      criteria_unevaluated: 1,
    });
    expect(unevaluatedCount(recommendation)).toBe(1);
    render(<RecommendationPanel recommendation={recommendation} />);
    expect(screen.getByText(/Not evaluated \(evidence not collected\)/)).toBeInTheDocument();
    expect(screen.queryByText("Not met")).not.toBeInTheDocument();
    expect(screen.getByText(/Missing data is not evidence of low risk/)).toBeInTheDocument();
  });

  it("labels the recommendation as advisory and not model-produced", () => {
    render(<RecommendationPanel recommendation={makeRecommendation()} />);
    expect(screen.getByText(/Advisory only/)).toBeInTheDocument();
    expect(screen.getByText(/not produced by the language model/)).toBeInTheDocument();
  });
});
