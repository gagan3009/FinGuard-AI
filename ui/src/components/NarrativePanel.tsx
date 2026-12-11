import type { Claim, Narrative, RemovedClaim } from "../api/types";
import { formatScore, plural } from "../lib/format";
import { claimTypeSpec, severitySpec } from "../lib/labels";
import { orderedSections, sectionTitle } from "../lib/sections";
import { Disclosure } from "./Disclosure";
import { CitationChips } from "./EvidenceViews";
import { Chip, Hash, Panel, SpecChip } from "./primitives";

function ClaimItem({ claim }: { claim: Claim }) {
  return (
    <li className="claim">
      <p className="claim__text">{claim.text}</p>
      <div className="claim__meta">
        <SpecChip spec={claimTypeSpec(claim.claim_type)} />
        <SpecChip spec={severitySpec(claim.severity)} />
        <CitationChips ids={claim.citations} />
      </div>
    </li>
  );
}

export function RemovedClaims({ removed }: { removed: readonly RemovedClaim[] }) {
  return (
    <Disclosure
      className="removed-claims-disclosure"
      summary={`Claims removed by the verifier (${removed.length})`}
    >
      <p className="muted">
        The verifier removed these statements because they did not cite evidence that supports
        them, or they failed another check (&quot;provenance or silence&quot;). They are{" "}
        <strong>not findings</strong> and are not part of the narrative or the recommendation. Only
        a sanitised preview, the reason codes and a hash of the original text are shown, so a
        reviewer can see what was stopped.
      </p>
      {removed.length === 0 ? (
        <p className="empty">The verifier removed no claims from this narrative.</p>
      ) : (
        <ul className="removed-claims">
          {removed.map((item) => (
            <li className="removed-claim" key={item.claim.claim_id}>
              <p className="removed-claim__preview">
                <span className="visually-hidden">Sanitised preview of a removed claim: </span>
                {item.claim.text}
              </p>
              <div className="claim__meta">
                <SpecChip spec={severitySpec(item.claim.severity)} />
                <Chip tone="muted">{sectionTitle(item.claim.section)}</Chip>
                <span className="muted">Reasons:</span>
                {item.reasons.map((reason) => (
                  <code key={reason}>{reason}</code>
                ))}
                <span className="muted">sha256</span>
                <Hash value={item.text_sha256} length={12} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </Disclosure>
  );
}

export function NarrativePanel({ narrative }: { narrative: Narrative | null | undefined }) {
  if (!narrative) {
    return (
      <Panel title="Narrative">
        <p className="empty">No narrative was produced for this case.</p>
      </Panel>
    );
  }
  const report = narrative.report;
  const missing = new Set(report.missing_sections ?? []);
  const sections = orderedSections(narrative.claims, report.missing_sections ?? []);
  const claimsBySection = new Map<string, Claim[]>();
  for (const claim of narrative.claims) {
    claimsBySection.set(claim.section, [...(claimsBySection.get(claim.section) ?? []), claim]);
  }
  return (
    <Panel title="Narrative">
      <p className="muted">
        Composed by {narrative.provider}
        {narrative.model ? ` (${narrative.model})` : ""}, then checked by the claim verifier:{" "}
        {plural(report.accepted_claims, "claim")} accepted of {report.total_claims}, citation
        coverage {formatScore(report.citation_coverage * 100, 0)}%. A statement is shown only if
        it cites evidence that supports it.
      </p>
      {sections.map((key) => {
        const claims = claimsBySection.get(key) ?? [];
        return (
          <div className="narrative-section" key={key}>
            <h3>{sectionTitle(key)}</h3>
            {claims.length > 0 ? (
              <ul className="claims">
                {claims.map((claim) => (
                  <ClaimItem claim={claim} key={claim.claim_id} />
                ))}
              </ul>
            ) : (
              <p className="section-missing">
                {missing.has(key)
                  ? "This section is missing: no statement for it passed verification, so nothing is shown rather than unsupported text."
                  : "No accepted content for this section."}
              </p>
            )}
          </div>
        );
      })}
      <RemovedClaims removed={narrative.removed ?? []} />
    </Panel>
  );
}
