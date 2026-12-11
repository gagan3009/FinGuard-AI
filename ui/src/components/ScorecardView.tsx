import type { AttackResult, MetricResult, MetricStatus, Scorecard } from "../api/types";
import { formatDateTime, plural } from "../lib/format";
import type { ChipSpec } from "../lib/labels";
import { Chip, Hash, KeyValueList, Panel, SpecChip, TableWrap } from "./primitives";

const OPERATOR_SYMBOL: Record<string, string> = { ">=": "≥", "<=": "≤", "==": "=", ">": ">", "<": "<" };

export function formatMetric(value: number, unit: string): string {
  switch (unit) {
    case "ratio":
      return `${Number((value * 100).toFixed(1))}%`;
    case "ms":
      return `${value.toLocaleString("en-US", { maximumFractionDigits: 2 })} ms`;
    case "count":
      return Number.isInteger(value)
        ? value.toLocaleString("en-US")
        : value.toLocaleString("en-US", { maximumFractionDigits: 2 });
    default:
      return `${value.toLocaleString("en-US", { maximumFractionDigits: 3 })} ${unit}`.trim();
  }
}

export function formatTarget(metric: Pick<MetricResult, "target" | "operator" | "unit">): string {
  if (metric.target === null || metric.target === undefined) return "No target";
  const symbol = OPERATOR_SYMBOL[metric.operator] ?? metric.operator;
  return `${symbol} ${formatMetric(metric.target, metric.unit)}`;
}

/** A metric with no measured value is NOT MEASURED whatever its status says. */
export function effectiveStatus(metric: Pick<MetricResult, "measured" | "status">): MetricStatus {
  return metric.measured === null || metric.measured === undefined ? "not_measured" : metric.status;
}

export function metricStatusSpec(status: MetricStatus): ChipSpec {
  switch (status) {
    case "pass":
      return { label: "Pass", tone: "ok", glyph: "✓" };
    case "fail":
      return { label: "Fail", tone: "bad", glyph: "✕" };
    case "not_measured":
      return { label: "NOT MEASURED", tone: "muted", glyph: "?" };
    default:
      return { label: "Info", tone: "info", glyph: "•" };
  }
}

function MeasuredValue({ metric }: { metric: MetricResult }) {
  if (metric.measured === null || metric.measured === undefined) {
    return <span className="not-measured">NOT MEASURED</span>;
  }
  return <strong>{formatMetric(metric.measured, metric.unit)}</strong>;
}

export function MetricTable({ title, metrics }: { title: string; metrics: MetricResult[] }) {
  return (
    <TableWrap label={`${title} table`}>
      <table className="data-table data-table--wrap">
        <caption className="table-caption">{title}</caption>
        <thead>
          <tr>
            <th scope="col">Metric</th>
            <th scope="col">Target</th>
            <th scope="col">Measured</th>
            <th scope="col">Status</th>
            <th scope="col">Method and notes</th>
          </tr>
        </thead>
        <tbody>
          {metrics.map((metric) => (
            <tr key={metric.id} data-status={effectiveStatus(metric)}>
              <th scope="row">
                {metric.name}
                {metric.sample_size != null ? (
                  <span className="muted block">Sample: {metric.sample_size.toLocaleString("en-US")}</span>
                ) : null}
              </th>
              <td>{formatTarget(metric)}</td>
              <td>
                <MeasuredValue metric={metric} />
              </td>
              <td>
                <SpecChip spec={metricStatusSpec(effectiveStatus(metric))} />
              </td>
              <td className="method">
                <p>{metric.method}</p>
                {metric.notes ? <p className="muted">{metric.notes}</p> : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableWrap>
  );
}

function AdversarialTable({ attacks }: { attacks: AttackResult[] }) {
  return (
    <TableWrap label="Adversarial scenarios table">
      <table className="data-table data-table--wrap">
        <caption className="table-caption">Red-team scenarios and how many attempts were blocked</caption>
        <thead>
          <tr>
            <th scope="col">Scenario</th>
            <th scope="col" className="num">
              Attempts
            </th>
            <th scope="col" className="num">
              Blocked
            </th>
            <th scope="col">Status</th>
            <th scope="col">Notes</th>
          </tr>
        </thead>
        <tbody>
          {attacks.map((attack) => (
            <tr key={attack.id}>
              <th scope="row">{attack.name}</th>
              <td className="num">{attack.attempts}</td>
              <td className="num">{attack.blocked}</td>
              <td>
                <SpecChip
                  spec={
                    attack.status === "pass"
                      ? { label: "Pass", tone: "ok", glyph: "✓" }
                      : { label: "Fail", tone: "bad", glyph: "✕" }
                  }
                />
              </td>
              <td className="method">{attack.notes}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableWrap>
  );
}

export function ScorecardView({ card }: { card: Scorecard }) {
  const kpis = card.kpis ?? [];
  const supporting = card.supporting ?? [];
  const attacks = card.adversarial ?? [];
  const limitations = card.limitations ?? [];
  const thresholds = card.thresholds ?? {};
  const ratified = thresholds.status === "ratified";
  const notMeasured = kpis.filter((k) => effectiveStatus(k) === "not_measured").length;
  const dataset = card.dataset;

  return (
    <div className="stack">
      <Panel title="Thresholds and run">
        <p className="chip-row">
          <Chip tone={ratified ? "ok" : "warn"} glyph={ratified ? "✓" : "!"}>
            {ratified ? "Thresholds ratified" : `Thresholds ${thresholds.status ?? "unknown"}`}
          </Chip>
          {thresholds.version ? <Chip tone="muted">Version {thresholds.version}</Chip> : null}
          {card.mode ? <Chip tone="info">{card.mode} mode</Chip> : null}
          {notMeasured > 0 ? (
            <Chip tone="muted" glyph="?">
              {plural(notMeasured, "KPI")} NOT MEASURED
            </Chip>
          ) : null}
        </p>
        {!ratified ? (
          <p>
            The targets below are <strong>proposed</strong>. They become acceptance criteria only
            after the Align gate ratifies them.
          </p>
        ) : null}
        <KeyValueList
          items={[
            { label: "Generated", value: formatDateTime(card.generated_at) },
            { label: "Orchestrator", value: card.orchestrator ?? "n/a" },
            { label: "Model provider", value: card.model_provider ?? "n/a" },
            {
              label: "Playbook",
              value: card.playbook ? (
                <>
                  {card.playbook.id} {card.playbook.version} <Hash value={card.playbook.hash} />
                </>
              ) : (
                "n/a"
              ),
            },
            { label: "Schema", value: card.schema_version ?? "n/a" },
          ]}
        />
      </Panel>

      {dataset ? (
        <Panel title="Dataset">
          <KeyValueList
            items={[
              { label: "Client", value: dataset.client },
              {
                label: "Synthetic",
                value: dataset.synthetic ? "Yes, synthetic data only" : "No, non-synthetic data",
              },
              { label: "Profile", value: dataset.profile ?? "n/a" },
              { label: "Seed", value: dataset.seed ?? "n/a" },
              { label: "Content hash", value: <Hash value={dataset.content_hash} /> },
              { label: "Alerts", value: dataset.alerts },
              { label: "Evaluated cases", value: dataset.evaluated_cases },
            ]}
          />
        </Panel>
      ) : null}

      <Panel title="KPIs against targets">
        <p className="muted">
          A KPI with no measured value is shown as NOT MEASURED. It is never estimated and never
          counted as a pass.
        </p>
        {kpis.length ? <MetricTable title="Key performance indicators" metrics={kpis} /> : <p className="empty">No KPIs in this scorecard.</p>}
      </Panel>

      <Panel title="Supporting metrics">
        {supporting.length ? (
          <MetricTable title="Supporting metrics" metrics={supporting} />
        ) : (
          <p className="empty">No supporting metrics in this scorecard.</p>
        )}
      </Panel>

      <Panel title="Adversarial scenarios">
        {attacks.length ? (
          <AdversarialTable attacks={attacks} />
        ) : (
          <p className="empty">No adversarial scenarios were run.</p>
        )}
      </Panel>

      <Panel title="Limitations">
        {limitations.length ? (
          <ul className="bullets">
            {limitations.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        ) : (
          <p className="empty">No limitations were recorded.</p>
        )}
      </Panel>
    </div>
  );
}
