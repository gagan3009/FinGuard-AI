import { useEffect, useId, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { Case, Decision, DispositionAction, Principal } from "../api/types";
import {
  MAX_RATIONALE_LENGTH,
  MIN_RATIONALE_LENGTH,
  agreesWithAdvisory,
  canDecide,
  rationaleLength,
} from "../lib/decision";
import { formatDateTime } from "../lib/format";
import {
  DECISION_HELP,
  DECISION_LABEL,
  caseStatusSpec,
  decisionSpec,
  recommendationSpec,
} from "../lib/labels";
import { ErrorAlert, KeyValueList, Panel, SpecChip } from "./primitives";

const ACTIONS: DispositionAction[] = ["approve", "escalate", "close"];

interface DecisionPanelProps {
  caseData: Case;
  principal: Principal | null;
  /** Called after the decision is recorded, with the saved decision. */
  onDecided: (decision: Decision) => void;
  /** Called when the case changed under the analyst (HTTP 409), so the page can reload it. */
  onConflict: () => void;
}

function DecidedSummary({ caseData }: { caseData: Case }) {
  const decision = caseData.decision;
  if (!decision) return null;
  const agreed = agreesWithAdvisory(caseData.recommendation?.action, decision.action);
  return (
    <>
      <p className="alert alert--ok" role="status">
        This case has been decided by a human analyst. The decision is final and is recorded in the
        audit trail.
      </p>
      <KeyValueList
        items={[
          { label: "Decision", value: <SpecChip spec={decisionSpec(decision.action)} /> },
          { label: "Case status", value: <SpecChip spec={caseStatusSpec(caseData.status)} /> },
          { label: "Decided by", value: decision.decided_by },
          { label: "Decided at", value: formatDateTime(decision.decided_at) },
          {
            label: "Advisory",
            value: caseData.recommendation ? (
              <>
                <SpecChip spec={recommendationSpec(caseData.recommendation.action)} />{" "}
                {agreed ? "agreed with" : "overridden by the analyst"}
              </>
            ) : (
              "none"
            ),
          },
        ]}
      />
      <p className="muted">Rationale recorded by the analyst:</p>
      <blockquote className="quote">{decision.rationale}</blockquote>
    </>
  );
}

export function DecisionPanel({ caseData, principal, onDecided, onConflict }: DecisionPanelProps) {
  const formId = useId();
  const [action, setAction] = useState<DispositionAction | null>(null);
  const [rationale, setRationale] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const confirmRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (confirming) confirmRef.current?.focus();
  }, [confirming]);

  if (caseData.decision) {
    return (
      <Panel title="Decision" className="decision">
        <DecidedSummary caseData={caseData} />
      </Panel>
    );
  }

  if (caseData.status === "failed") {
    return (
      <Panel title="Decision" className="decision">
        <p className="alert alert--error">
          Investigation of this case failed, so there is no evidence to decide on. Retry the
          investigation first.
        </p>
      </Panel>
    );
  }

  if (caseData.status !== "pending_review") {
    return (
      <Panel title="Decision" className="decision">
        <p className="muted">
          This case is {caseData.status.replace("_", " ")} and cannot be decided.
        </p>
      </Panel>
    );
  }

  if (!canDecide(principal)) {
    return (
      <Panel title="Decision" className="decision">
        <p className="alert alert--info">
          Only a human analyst can record a decision. You are signed in as{" "}
          <strong>{principal?.display_name ?? "an unknown user"}</strong>
          {principal ? ` (${principal.roles.join(", ")}; ${principal.kind})` : ""}, so you can
          review this case but not decide it.
        </p>
      </Panel>
    );
  }

  const recommended = caseData.recommendation?.action;
  const disagrees = action !== null && !agreesWithAdvisory(recommended, action);
  const length = rationaleLength(rationale);
  const tooShort = length < MIN_RATIONALE_LENGTH;
  const tooLong = rationale.length > MAX_RATIONALE_LENGTH;
  const ready = action !== null && !tooShort && !tooLong;

  const submit = async () => {
    if (!action || !ready) return;
    setSubmitting(true);
    setError(null);
    try {
      const decision = await api.decide(caseData.case_id, action, rationale);
      onDecided(decision);
    } catch (reason) {
      setError(reason);
      setConfirming(false);
      if (reason instanceof ApiError && reason.status === 409) onConflict();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Panel title="Your decision" className="decision">
      <p className="muted">
        FinGuard recommends; you decide. Nothing happens to this case until you record a decision,
        and every decision is written to the audit trail with your rationale.
      </p>
      <form
        id={formId}
        onSubmit={(event) => {
          event.preventDefault();
          if (ready) setConfirming(true);
        }}
      >
        <fieldset className="decision__options" disabled={submitting || confirming}>
          <legend>Disposition</legend>
          {ACTIONS.map((value) => (
            <label className="decision__option" key={value}>
              <input
                type="radio"
                name={`${formId}-action`}
                value={value}
                checked={action === value}
                onChange={() => setAction(value)}
              />
              <span>
                <strong>{DECISION_LABEL[value]}</strong>
                <span>{DECISION_HELP[value]}</span>
              </span>
            </label>
          ))}
        </fieldset>

        {disagrees ? (
          <p className="override-notice" role="status">
            This differs from the advisory recommendation (
            {recommendationSpec(recommended).label}). That is allowed. Your rationale is recorded as
            a deliberate override of the advisory.
          </p>
        ) : null}

        <div className="field">
          <label htmlFor={`${formId}-rationale`}>Rationale (required)</label>
          <textarea
            id={`${formId}-rationale`}
            rows={5}
            value={rationale}
            disabled={submitting || confirming}
            maxLength={MAX_RATIONALE_LENGTH}
            aria-describedby={`${formId}-count`}
            aria-invalid={length > 0 && tooShort}
            onChange={(event) => setRationale(event.target.value)}
            placeholder="State the evidence you relied on and why you chose this disposition."
          />
        </div>
        <p
          id={`${formId}-count`}
          className={`char-count${length > 0 && tooShort ? " is-short" : ""}`}
        >
          <span>
            {tooShort
              ? `At least ${MIN_RATIONALE_LENGTH} characters are required.`
              : "Rationale is long enough."}
          </span>
          <span>
            {length} / {MAX_RATIONALE_LENGTH}
          </span>
        </p>

        <ErrorAlert error={error} title="The decision was not recorded">
          {error instanceof ApiError && error.status === 409 ? (
            <button type="button" className="btn" onClick={onConflict}>
              Reload the case
            </button>
          ) : null}
        </ErrorAlert>

        {confirming && action ? (
          <div className="confirm-box" ref={confirmRef} tabIndex={-1} role="group" aria-label="Confirm decision">
            <p>
              Record <strong>{DECISION_LABEL[action]}</strong> for case{" "}
              <code>{caseData.case_id}</code>? A decision cannot be changed once it is recorded.
            </p>
            <div className="btn-row">
              <button
                type="button"
                className="btn btn--primary"
                disabled={submitting}
                onClick={() => void submit()}
              >
                {submitting ? "Recording…" : "Record decision"}
              </button>
              <button
                type="button"
                className="btn"
                disabled={submitting}
                onClick={() => setConfirming(false)}
              >
                Go back
              </button>
            </div>
          </div>
        ) : (
          <div className="btn-row">
            <button type="submit" className="btn btn--primary" disabled={!ready}>
              Review decision
            </button>
          </div>
        )}
      </form>
    </Panel>
  );
}
