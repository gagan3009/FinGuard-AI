import type { ToolCallRecord } from "../api/types";
import { formatAttrs, formatDateTime, formatDuration, plural } from "../lib/format";
import { Chip, Panel, TableWrap } from "./primitives";

export function isRefused(call: ToolCallRecord): boolean {
  return call.allowed === false;
}

export function RunTrace({ trace }: { trace: readonly ToolCallRecord[] }) {
  const refused = trace.filter(isRefused).length;
  return (
    <Panel title="Run trace">
      <p className="muted">
        The agent is bounded: it can only call tools on the approved playbook&apos;s allow-list,
        with validated arguments, and every call is recorded here. A refused call was stopped
        before it ran; nothing was executed and the rejected payload was not stored.
      </p>
      {trace.length === 0 ? (
        <p className="empty">No tool calls were recorded for this case.</p>
      ) : (
        <>
          <p
            className={refused > 0 ? "alert alert--error" : "alert alert--ok"}
            role="status"
          >
            {plural(trace.length, "tool call")} recorded.{" "}
            {refused > 0
              ? `${refused} REFUSED by the guard.`
              : "None were refused: every call stayed inside the allow-list."}
          </p>
          <TableWrap label="Run trace table">
            <table className="data-table trace">
              <caption className="table-caption">Tool calls in the order they were made</caption>
              <thead>
                <tr>
                  <th scope="col">Step</th>
                  <th scope="col">Tool</th>
                  <th scope="col">Arguments</th>
                  <th scope="col">Outcome</th>
                  <th scope="col">Started</th>
                  <th scope="col" className="num">
                    Duration
                  </th>
                  <th scope="col">Evidence</th>
                </tr>
              </thead>
              <tbody>
                {trace.map((call, index) => {
                  const blocked = isRefused(call);
                  return (
                    <tr
                      key={`${call.step_id}-${index}`}
                      className={blocked ? "is-refused" : undefined}
                      data-refused={blocked ? "true" : "false"}
                    >
                      <th scope="row">{call.step_id}</th>
                      <td>
                        <code>{call.tool}</code>
                      </td>
                      <td className="args">{formatAttrs(call.args) || "none"}</td>
                      <td>
                        {blocked ? (
                          <Chip tone="bad" glyph="✕">
                            REFUSED
                          </Chip>
                        ) : (
                          <Chip tone={call.error ? "warn" : "ok"} glyph={call.error ? "!" : "✓"}>
                            {call.error ? "Allowed, failed" : "Allowed"}
                          </Chip>
                        )}
                        {call.error ? (
                          <p className="trace__reason">
                            <span className="visually-hidden">Reason: </span>
                            {call.error}
                          </p>
                        ) : null}
                      </td>
                      <td>{formatDateTime(call.started_at)}</td>
                      <td className="num">{formatDuration(call.duration_ms)}</td>
                      <td>
                        {call.evidence_ids && call.evidence_ids.length > 0
                          ? call.evidence_ids.join(", ")
                          : "none"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </TableWrap>
        </>
      )}
    </Panel>
  );
}
