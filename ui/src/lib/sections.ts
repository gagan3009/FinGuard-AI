import type { Claim } from "../api/types";
import { humanize } from "./format";

/** Titles and order of the sections the approved playbooks require (playbooks/*.yaml). */
export const SECTION_TITLES: Record<string, string> = {
  account_overview: "Account and customer context",
  activity: "Transaction activity",
  risk_indicators: "Risk indicators",
  network_context: "Network and relationship context",
  policy_alignment: "Policy and typology alignment",
  mitigating_factors: "Mitigating factors and limits",
  recommendation: "Recommendation for analyst review",
};

const KNOWN_ORDER = Object.keys(SECTION_TITLES);

export function sectionTitle(key: string): string {
  return SECTION_TITLES[key] ?? humanize(key);
}

/**
 * Section keys in playbook order. The API does not ship the playbook, so the known order is
 * used first; sections it does not know follow in the order their claims appear, and sections
 * with no accepted claim (the verifier's missing_sections) are included so they can be flagged.
 */
export function orderedSections(claims: readonly Claim[], missing: readonly string[] = []): string[] {
  const seen: string[] = [];
  for (const key of [...claims.map((c) => c.section), ...missing]) {
    if (!seen.includes(key)) seen.push(key);
  }
  const rank = (key: string, index: number) => {
    const known = KNOWN_ORDER.indexOf(key);
    return known >= 0 ? known : KNOWN_ORDER.length + index;
  };
  return seen
    .map((key, index) => ({ key, rank: rank(key, index) }))
    .sort((a, b) => a.rank - b.rank)
    .map((entry) => entry.key);
}
