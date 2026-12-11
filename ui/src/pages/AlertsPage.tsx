import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { AlertSummary, CaseStatus } from "../api/types";
import { ErrorAlert, Loading, SpecChip, TableWrap } from "../components/primitives";
import { formatDateTime, formatScore } from "../lib/format";
import { caseStatusSpec, decisionSpec, recommendationSpec } from "../lib/labels";
import { usePageTitle } from "../lib/usePageTitle";

type StatusFilter = "all" | "none" | CaseStatus;
type SortOrder = "default" | "score" | "newest";

const STATUS_FILTERS: { value: StatusFilter; label: string }[] = [
  { value: "all", label: "All alerts" },
  { value: "none", label: "No case yet" },
  { value: "pending_review", label: "Pending review" },
  { value: "approved", label: "Approved" },
  { value: "escalated", label: "Escalated" },
  { value: "closed", label: "Closed" },
  { value: "failed", label: "Failed" },
];

function statusOf(row: AlertSummary): StatusFilter {
  return row.case_status ?? "none";
}

export function caseTarget(row: AlertSummary): string {
  return row.case_id
    ? `/cases/${encodeURIComponent(row.case_id)}`
    : `/alerts/${encodeURIComponent(row.alert.alert_id)}`;
}

export function AlertsPage() {
  usePageTitle("Alerts");
  const navigate = useNavigate();
  const [rows, setRows] = useState<AlertSummary[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [filter, setFilter] = useState<StatusFilter>("all");
  const [sort, setSort] = useState<SortOrder>("default");
  const [search, setSearch] = useState("");
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    api
      .alerts(controller.signal)
      .then(setRows)
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason);
      });
    return () => controller.abort();
  }, [reloadKey]);

  const reload = useCallback(() => {
    setRows(null);
    setReloadKey((key) => key + 1);
  }, []);

  const counts = useMemo(() => {
    const result = new Map<StatusFilter, number>();
    for (const row of rows ?? []) result.set(statusOf(row), (result.get(statusOf(row)) ?? 0) + 1);
    return result;
  }, [rows]);

  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const filtered = (rows ?? []).filter(
      (row) =>
        (filter === "all" || statusOf(row) === filter) &&
        (!needle ||
          row.alert.alert_id.toLowerCase().includes(needle) ||
          row.alert.account_id.toLowerCase().includes(needle) ||
          row.alert.trigger_code.toLowerCase().includes(needle)),
    );
    if (sort === "score") {
      return [...filtered].sort((a, b) => b.alert.trigger_score - a.alert.trigger_score);
    }
    if (sort === "newest") {
      return [...filtered].sort((a, b) => b.alert.created_at.localeCompare(a.alert.created_at));
    }
    return filtered;
  }, [rows, filter, sort, search]);

  return (
    <div className="page">
      <div className="page__head">
        <h1>Alert queue</h1>
        <p className="lead">
          Open an alert to investigate it. FinGuard gathers the evidence, checks the narrative
          and recommends an action; you make the decision.
        </p>
      </div>

      <ErrorAlert error={error} title="The alert queue could not be loaded">
        <button type="button" className="btn" onClick={reload}>
          Try again
        </button>
      </ErrorAlert>

      {!rows && !error ? <Loading label="Loading alerts…" /> : null}

      {rows ? (
        <>
          <form className="toolbar" onSubmit={(event) => event.preventDefault()} role="search">
            <div className="field">
              <label htmlFor="alert-status-filter">Case status</label>
              <select
                id="alert-status-filter"
                value={filter}
                onChange={(event) => setFilter(event.target.value as StatusFilter)}
              >
                {STATUS_FILTERS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                    {option.value === "all"
                      ? ` (${rows.length})`
                      : ` (${counts.get(option.value) ?? 0})`}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="alert-search">Search</label>
              <input
                id="alert-search"
                type="search"
                value={search}
                placeholder="Alert, account or trigger"
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="alert-sort">Sort by</label>
              <select
                id="alert-sort"
                value={sort}
                onChange={(event) => setSort(event.target.value as SortOrder)}
              >
                <option value="default">Queue order</option>
                <option value="score">Trigger score, highest first</option>
                <option value="newest">Newest first</option>
              </select>
            </div>
            <button type="button" className="btn" onClick={reload}>
              Refresh
            </button>
          </form>

          <p className="muted" role="status" aria-live="polite">
            Showing {visible.length} of {rows.length} alerts.
          </p>

          {visible.length === 0 ? (
            <p className="empty">No alerts match the current filter.</p>
          ) : (
            <TableWrap label="Alert queue table">
              <table className="data-table">
                <caption className="table-caption">
                  Alerts with their case status, advisory recommendation and decision
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Alert</th>
                    <th scope="col">Created</th>
                    <th scope="col">Account</th>
                    <th scope="col">Trigger</th>
                    <th scope="col" className="num">
                      Score
                    </th>
                    <th scope="col">Case status</th>
                    <th scope="col">Recommendation</th>
                    <th scope="col">Decision</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((row) => (
                    <tr
                      key={row.alert.alert_id}
                      className="is-clickable"
                      onClick={() => navigate(caseTarget(row))}
                    >
                      <th scope="row">
                        <Link to={caseTarget(row)} onClick={(event) => event.stopPropagation()}>
                          {row.alert.alert_id}
                          <span className="visually-hidden">
                            {row.case_id ? ", open case" : ", investigate and open case"}
                          </span>
                        </Link>
                      </th>
                      <td>{formatDateTime(row.alert.created_at)}</td>
                      <td>
                        <code>{row.alert.account_id}</code>
                      </td>
                      <td>
                        <code>{row.alert.trigger_code}</code>
                      </td>
                      <td className="num">{formatScore(row.alert.trigger_score)}</td>
                      <td>
                        <SpecChip spec={caseStatusSpec(row.case_status)} />
                      </td>
                      <td>
                        {row.recommended_action ? (
                          <SpecChip spec={recommendationSpec(row.recommended_action)} />
                        ) : (
                          <span className="muted">Not investigated</span>
                        )}
                      </td>
                      <td>
                        {row.case_id ? (
                          <SpecChip spec={decisionSpec(row.decision)} />
                        ) : (
                          <span className="muted">n/a</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableWrap>
          )}
        </>
      ) : null}
    </div>
  );
}
