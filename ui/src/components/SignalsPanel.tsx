import type { SignalResult } from "../api/types";
import { clamp01, formatDateTime, formatScore, plural } from "../lib/format";
import { severitySpec } from "../lib/labels";
import { Chip, Panel, SpecChip } from "./primitives";

function SignalCard({ signal }: { signal: SignalResult }) {
  const reasons = signal.reason_codes ?? [];
  const sources = signal.source_txn_ids?.length ?? 0;
  return (
    <li className="signal">
      <div className="signal__head">
        <h3 className="signal__name">{signal.name}</h3>
        <Chip tone="muted">{signal.kind === "model" ? "Model" : "Rule"}</Chip>
        <Chip tone={signal.triggered ? "bad" : "ok"} glyph={signal.triggered ? "!" : "✓"}>
          {signal.triggered ? "Triggered" : "Not triggered"}
        </Chip>
        <SpecChip spec={severitySpec(signal.severity)} />
      </div>
      <div className={`scorebar${signal.triggered ? " scorebar--triggered" : ""}`}>
        <span className="scorebar__track" aria-hidden="true">
          <span className="scorebar__fill" style={{ width: `${clamp01(signal.score) * 100}%` }} />
        </span>
        <span className="scorebar__value">
          <span className="visually-hidden">Score </span>
          {formatScore(signal.score)}
          <span className="visually-hidden"> out of 1.00</span>
        </span>
      </div>
      {reasons.length > 0 ? (
        <ul className="reasons" aria-label={`Reason codes for ${signal.name}`}>
          {reasons.map((reason) => (
            <li key={reason.code}>
              <strong>{reason.label}</strong>: {reason.observed} <code>{reason.code}</code>
              {reason.contribution != null ? (
                <span className="muted"> contribution {formatScore(reason.contribution)}</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">No reason codes were recorded.</p>
      )}
      <p className="muted">
        <code>{signal.code}</code> for <code>{signal.subject_id}</code>, as of{" "}
        {formatDateTime(signal.as_of)}
        {sources > 0 ? `, from ${plural(sources, "source transaction")}` : ""}
        {signal.model_version ? `, model ${signal.model_version}` : ""}.
      </p>
    </li>
  );
}

export function SignalsPanel({ signals }: { signals: readonly SignalResult[] }) {
  const triggered = signals.filter((signal) => signal.triggered).length;
  return (
    <Panel title="Risk signals">
      {signals.length === 0 ? (
        <p className="empty">No signals were computed for this case.</p>
      ) : (
        <>
          <p className="muted">
            {triggered} of {signals.length} signals triggered. Scores run from 0 to 1; a signal
            triggers according to its own validated threshold.
          </p>
          <ul className="signal-list">
            {signals.map((signal) => (
              <SignalCard signal={signal} key={signal.signal_id} />
            ))}
          </ul>
        </>
      )}
    </Panel>
  );
}
