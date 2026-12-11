import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { MetricResult } from "../api/types";
import { MetricTable, effectiveStatus } from "./ScorecardView";

const metric = (overrides: Partial<MetricResult>): MetricResult => ({
  id: "faster_handling",
  name: "Faster handling",
  target: 0.3,
  operator: ">=",
  unit: "ratio",
  measured: null,
  status: "pass",
  method: "SME timing sessions",
  ...overrides,
});

describe("ScorecardView", () => {
  it("never shows an unmeasured metric as passing or as zero", () => {
    expect(effectiveStatus({ measured: null, status: "pass" })).toBe("not_measured");
    render(<MetricTable title="KPIs" metrics={[metric({ measured: null, status: "pass" })]} />);
    expect(screen.getAllByText("NOT MEASURED").length).toBeGreaterThan(0);
    expect(screen.queryByText("Pass")).not.toBeInTheDocument();
    expect(screen.queryByText("0%")).not.toBeInTheDocument();
  });

  it("shows a measured value with its own status", () => {
    render(
      <MetricTable
        title="KPIs"
        metrics={[metric({ id: "coverage", name: "Citation coverage", measured: 1, status: "pass" })]}
      />,
    );
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.getByText("Pass")).toBeInTheDocument();
  });
});
