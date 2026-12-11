import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { AuditEvent } from "../api/types";
import { formatDateTime } from "../lib/format";
import { JsonView } from "./Disclosure";
import { ErrorAlert, Hash, Loading, Panel, TableWrap } from "./primitives";

interface AuditTrailProps {
  caseId: string;
  /** Bump to re-read the trail, for example after a decision appended events. */
  refreshKey?: number;
}

export function AuditTrail({ caseId, refreshKey = 0 }: AuditTrailProps) {
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    api
      .caseAudit(caseId, controller.signal)
      .then(setEvents)
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason);
      });
    return () => controller.abort();
  }, [caseId, refreshKey, attempt]);

  const retry = useCallback(() => setAttempt((value) => value + 1), []);

  return (
    <Panel title="Audit trail">
      <p className="muted">
        A tamper-evident log: each event carries the hash of the one before it. The chain is
        verified from the top bar.
      </p>
      <ErrorAlert error={error} title="The audit trail could not be loaded">
        <button type="button" className="btn" onClick={retry}>
          Try again
        </button>
      </ErrorAlert>
      {!events && !error ? <Loading label="Loading the audit trail…" /> : null}
      {events && events.length === 0 ? <p className="empty">No audit events for this case.</p> : null}
      {events && events.length > 0 ? (
        <TableWrap label="Audit trail table">
          <table className="data-table">
            <caption className="table-caption">Audit events for this case, oldest first</caption>
            <thead>
              <tr>
                <th scope="col" className="num">
                  Seq
                </th>
                <th scope="col">Time</th>
                <th scope="col">Actor</th>
                <th scope="col">Kind</th>
                <th scope="col">Action</th>
                <th scope="col">Payload</th>
                <th scope="col">Hash</th>
              </tr>
            </thead>
            <tbody>
              {events.map((event) => (
                <tr key={event.seq}>
                  <th scope="row" className="num">
                    {event.seq}
                  </th>
                  <td>{formatDateTime(event.ts)}</td>
                  <td>{event.actor}</td>
                  <td>{event.actor_kind}</td>
                  <td>
                    <code>{event.action}</code>
                  </td>
                  <td>
                    <JsonView value={event.payload ?? {}} label={`Payload of event ${event.seq}`} />
                  </td>
                  <td>
                    <Hash value={event.hash} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableWrap>
      ) : null}
    </Panel>
  );
}
