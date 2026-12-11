import type { DispositionAction, Principal, RecommendedAction } from "../api/types";

export const MIN_RATIONALE_LENGTH = 10;
export const MAX_RATIONALE_LENGTH = 2000;

/** Only a human with the analyst role can decide (the backend enforces the same rule). */
export function canDecide(principal: Principal | null | undefined): boolean {
  return !!principal && principal.kind === "human" && principal.roles.includes("analyst");
}

export function isAnalyst(principal: Principal | null | undefined): boolean {
  return !!principal && principal.roles.includes("analyst");
}

/** Mirrors the backend's agrees_with_recommendation: approving accepts the advisory as given. */
export function agreesWithAdvisory(
  recommended: RecommendedAction | null | undefined,
  action: DispositionAction,
): boolean {
  return action === "approve" || action === recommended;
}

export function rationaleLength(text: string): number {
  return text.trim().length;
}
