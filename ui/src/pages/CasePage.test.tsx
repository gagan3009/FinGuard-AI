import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { Principal } from "../api/types";
import { SessionModeProvider } from "../lib/SessionModeContext";
import { ANALYST, AUDITOR, makeCase, makeDecision, makeRecommendation } from "../test/fixtures";
import { CasePage } from "./CasePage";

let signedIn: Principal = ANALYST;

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({
    phase: "signedIn",
    token: "t",
    principal: signedIn,
    isAnalyst: signedIn.roles.includes("analyst"),
    notice: null,
    signIn: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("../auth/StatusContext", () => ({
  useSystemStatus: () => ({
    status: null,
    loaded: true,
    audit: null,
    auditError: null,
    refreshAudit: vi.fn().mockResolvedValue(undefined),
  }),
}));

function renderCase(mode?: "baseline") {
  if (mode) window.sessionStorage.setItem("finguard.mode", mode);
  return render(
    <SessionModeProvider>
      <MemoryRouter
        initialEntries={["/cases/CASE-1"]}
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
      >
        <Routes>
          <Route path="/cases/:caseId" element={<CasePage />} />
        </Routes>
      </MemoryRouter>
    </SessionModeProvider>,
  );
}

describe("CasePage", () => {
  beforeEach(() => {
    signedIn = ANALYST;
  });

  it("shows the recommendation, the sections and the decision form for a pending case", async () => {
    vi.spyOn(api, "getCase").mockResolvedValue(makeCase());
    renderCase();
    expect(await screen.findByRole("heading", { name: "Case CASE-1" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Overview" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /Run trace/ })).toBeInTheDocument();
    expect(screen.getByText("Advisory recommendation")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Review decision" })).toBeDisabled();
  });

  it("does not offer a decision to an auditor, and has no timing session for them", async () => {
    signedIn = AUDITOR;
    vi.spyOn(api, "getCase").mockResolvedValue(makeCase());
    renderCase();
    await screen.findByRole("heading", { name: "Case CASE-1" });
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start timing" })).not.toBeInTheDocument();
  });

  it("shows the final decision on a decided case", async () => {
    vi.spyOn(api, "getCase").mockResolvedValue(
      makeCase({ status: "escalated", decision: makeDecision(), recommendation: makeRecommendation() }),
    );
    renderCase();
    expect(await screen.findByText(/The decision is final/)).toBeInTheDocument();
  });

  it("explains a failed investigation and retries it", async () => {
    vi.spyOn(api, "getCase").mockResolvedValue(
      makeCase({ status: "failed", recommendation: null, failure_reason: "Tool budget exceeded." }),
    );
    const create = vi.spyOn(api, "createCase").mockResolvedValue(makeCase());
    renderCase();
    expect(await screen.findByText(/Tool budget exceeded\./)).toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry the investigation" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith("ALR-1"));
    expect(await screen.findByText("Advisory recommendation")).toBeInTheDocument();
  });

  it("hides FinGuard's evidence and the decision panel in a baseline session", async () => {
    vi.spyOn(api, "getCase").mockResolvedValue(makeCase());
    renderCase("baseline");
    expect(await screen.findByText(/This is a baseline session/)).toBeInTheDocument();
    expect(screen.queryByText("Advisory recommendation")).not.toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Customer (KYC)" })).toBeInTheDocument();
  });

  it("records a timing mark with the session mode", async () => {
    vi.spyOn(api, "getCase").mockResolvedValue(makeCase());
    const timing = vi.spyOn(api, "recordTiming").mockResolvedValue(undefined);
    renderCase();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Start timing" }));
    await waitFor(() => expect(timing).toHaveBeenCalledWith("CASE-1", "case_opened", "poc"));
    expect(await screen.findByRole("button", { name: "Context complete" })).toBeInTheDocument();
  });

  it("reports a load failure with a way to retry", async () => {
    vi.spyOn(api, "getCase").mockRejectedValue(new Error("boom"));
    renderCase();
    expect(await screen.findByText(/The case could not be loaded/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});
