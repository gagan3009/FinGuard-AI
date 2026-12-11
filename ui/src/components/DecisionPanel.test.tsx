import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import type { Case, Principal } from "../api/types";
import { AGENT, ANALYST, AUDITOR, makeCase, makeDecision, makeRecommendation } from "../test/fixtures";
import { DecisionPanel } from "./DecisionPanel";

const RATIONALE = "Shared devices and collector payees support escalation.";

function setup(overrides: Partial<Case> = {}, principal: Principal | null = ANALYST) {
  const onDecided = vi.fn();
  const onConflict = vi.fn();
  render(
    <DecisionPanel
      caseData={makeCase(overrides)}
      principal={principal}
      onDecided={onDecided}
      onConflict={onConflict}
    />,
  );
  return { onDecided, onConflict, user: userEvent.setup() };
}

describe("DecisionPanel", () => {
  it("preselects nothing and cannot be submitted until an action and a rationale exist", async () => {
    const { user } = setup();
    const review = screen.getByRole("button", { name: "Review decision" });
    for (const radio of screen.getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(review).toBeDisabled();

    await user.click(screen.getByRole("radio", { name: /Escalate/ }));
    expect(review).toBeDisabled();

    await user.type(screen.getByLabelText(/Rationale/), "too short");
    expect(review).toBeDisabled();
    expect(screen.getByText(/At least 10 characters are required/)).toBeInTheDocument();

    await user.clear(screen.getByLabelText(/Rationale/));
    await user.type(screen.getByLabelText(/Rationale/), RATIONALE);
    expect(review).toBeEnabled();
  });

  it("flags a choice that differs from the advisory as an override", async () => {
    const { user } = setup({ recommendation: makeRecommendation({ action: "close" }) });
    await user.click(screen.getByRole("radio", { name: /Close/ }));
    expect(screen.queryByText(/differs from the advisory/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Escalate/ }));
    expect(screen.getByText(/differs from the advisory recommendation \(Close\)/)).toBeInTheDocument();
  });

  it("records nothing until the analyst confirms, then sends exactly what was chosen", async () => {
    const decide = vi.spyOn(api, "decide").mockResolvedValue(makeDecision());
    const { user, onDecided } = setup();
    await user.click(screen.getByRole("radio", { name: /Escalate/ }));
    await user.type(screen.getByLabelText(/Rationale/), RATIONALE);
    await user.click(screen.getByRole("button", { name: "Review decision" }));

    expect(decide).not.toHaveBeenCalled();
    expect(screen.getByText(/cannot be changed once it is recorded/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Record decision" }));
    await waitFor(() => expect(onDecided).toHaveBeenCalledTimes(1));
    expect(decide).toHaveBeenCalledWith("CASE-1", "escalate", RATIONALE);
  });

  it("says the decision was NOT recorded when the audit store is unavailable", async () => {
    vi.spyOn(api, "decide").mockRejectedValue(new ApiError(503, "", "decision"));
    const { user, onDecided } = setup();
    await user.click(screen.getByRole("radio", { name: /Close/ }));
    await user.type(screen.getByLabelText(/Rationale/), RATIONALE);
    await user.click(screen.getByRole("button", { name: "Review decision" }));
    await user.click(screen.getByRole("button", { name: "Record decision" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/NOT recorded/);
    expect(onDecided).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Review decision" })).toBeInTheDocument();
  });

  it("asks for a reload when the case changed under the analyst (409)", async () => {
    vi.spyOn(api, "decide").mockRejectedValue(new ApiError(409, "already decided", "decision"));
    const { user, onDecided, onConflict } = setup();
    await user.click(screen.getByRole("radio", { name: /Approve/ }));
    await user.type(screen.getByLabelText(/Rationale/), RATIONALE);
    await user.click(screen.getByRole("button", { name: "Review decision" }));
    await user.click(screen.getByRole("button", { name: "Record decision" }));

    expect(await screen.findByRole("button", { name: "Reload the case" })).toBeInTheDocument();
    expect(onConflict).toHaveBeenCalled();
    expect(onDecided).not.toHaveBeenCalled();
  });

  it.each([
    ["an auditor", AUDITOR],
    ["a service principal", AGENT],
  ])("gives %s no way to decide", (_label, principal) => {
    setup({}, principal);
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /decision/i })).not.toBeInTheDocument();
    expect(screen.getByText(/Only a human analyst can record a decision/)).toBeInTheDocument();
  });

  it("shows the final decision and no form once decided", () => {
    setup({
      status: "escalated",
      decision: makeDecision({ action: "escalate" }),
      recommendation: makeRecommendation({ action: "close" }),
    });
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.getByText(/The decision is final/)).toBeInTheDocument();
    expect(screen.getByText(/overridden by the analyst/)).toBeInTheDocument();
  });

  it("offers no decision on a failed case", () => {
    setup({ status: "failed", recommendation: null });
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.getByText(/Retry the investigation first/)).toBeInTheDocument();
  });
});
