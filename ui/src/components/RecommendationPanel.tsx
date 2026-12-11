import type { CriterionResult, Recommendation } from "../api/types";
import { recommendationSpec } from "../lib/labels";
import { CitationChips } from "./EvidenceViews";
import { Chip, Panel, SpecChip } from "./primitives";

export type CriterionState = "met" | "unmet" | "unknown";

/** A criterion whose evidence was not collected is unknown. It is never reported as not met. */
export function criterionState(criterion: CriterionResult): CriterionState {
  if (criterion.evaluated === false) return "unknown";
  return criterion.met ? "met" : "unmet";
}

export function unevaluatedCount(recommendation: Recommendation): number {
  return (
    recommendation.criteria_unevaluated ??
    recommendation.criteria.filter((criterion) => criterion.evaluated === false).length
  );
}

export function CriteriaList({ criteria }: { criteria: readonly CriterionResult[] }) {
  return (
    <ul className="criteria" aria-label="Escalation criteria">
      {criteria.map((criterion) => {
        const state = criterionState(criterion);
        return (
          <li className={`criterion criterion--${state}`} key={criterion.criterion_id}>
            <div className="criterion__head">
              <span className="criterion__id">{criterion.criterion_id}</span>
              {state === "met" ? (
                <Chip tone="ok" glyph="✓">
                  Met
                </Chip>
              ) : null}
              {state === "unmet" ? (
                <Chip tone="muted" glyph="–">
                  Not met
                </Chip>
              ) : null}
              {state === "unknown" ? (
                <Chip tone="warn" glyph="?" className="chip--unknown">
                  Not evaluated (evidence not collected)
                </Chip>
              ) : null}
            </div>
            <p>{criterion.description}</p>
            {criterion.detail ? <p className="criterion__detail muted">{criterion.detail}</p> : null}
            <p className="chip-row">
              <span className="muted">Policy</span>
              <code>{criterion.passage_id}</code>
              {criterion.evidence_ids && criterion.evidence_ids.length > 0 ? (
                <>
                  <span className="muted">Evidence</span>
                  <CitationChips ids={criterion.evidence_ids} />
                </>
              ) : null}
            </p>
          </li>
        );
      })}
    </ul>
  );
}

export function RecommendationPanel({
  recommendation,
}: {
  recommendation: Recommendation | null | undefined;
}) {
  if (!recommendation) {
    return (
      <Panel title="Advisory recommendation">
        <p className="empty">No recommendation was produced for this case.</p>
      </Panel>
    );
  }
  const unevaluated = unevaluatedCount(recommendation);
  return (
    <Panel title="Advisory recommendation">
      <p className="advisory-note">
        <strong>Advisory only.</strong> This recommendation comes from a deterministic rule engine
        that applies the approved playbook&apos;s criteria to the collected evidence. It is not
        produced by the language model, and the decision stays with a human analyst.
      </p>
      <div className="rec-summary">
        <div className="rec-summary__item">
          <span className="rec-summary__label">Recommended action</span>
          <span className="rec-summary__value">
            <SpecChip spec={recommendationSpec(recommendation.action)} />
          </span>
        </div>
        <div className="rec-summary__item">
          <span className="rec-summary__label">Confidence</span>
          <span className="rec-summary__value">{recommendation.confidence}</span>
        </div>
        <div className="rec-summary__item">
          <span className="rec-summary__label">Criteria met</span>
          <span className="rec-summary__value">
            {recommendation.criteria_met} of {recommendation.criteria_total}
          </span>
        </div>
        <div className="rec-summary__item">
          <span className="rec-summary__label">Not evaluated</span>
          <span className="rec-summary__value">
            {unevaluated}
            <span className="visually-hidden"> criteria not evaluated</span>
          </span>
        </div>
      </div>
      {unevaluated > 0 ? (
        <p className="alert alert--warn">
          {unevaluated === 1
            ? "1 criterion was not evaluated because the evidence needed to judge it was not collected. It counts as neither met nor unmet."
            : `${unevaluated} criteria were not evaluated because the evidence needed to judge them was not collected. They count as neither met nor unmet.`}{" "}
          Missing data is not evidence of low risk.
        </p>
      ) : null}
      <p>{recommendation.rationale}</p>
      <CriteriaList criteria={recommendation.criteria} />
    </Panel>
  );
}
