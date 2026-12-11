import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { Case, ReportFormat } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useSystemStatus } from "../auth/StatusContext";
import { AuditTrail } from "../components/AuditTrail";
import { BaselinePanel } from "../components/BaselinePanel";
import { DecisionPanel } from "../components/DecisionPanel";
import { EvidenceList, EvidenceProvider } from "../components/EvidenceViews";
import { NarrativePanel } from "../components/NarrativePanel";
import { NetworkPanel } from "../components/NetworkPanel";
import { PolicyPanel } from "../components/PolicyPanel";
import { RecommendationPanel } from "../components/RecommendationPanel";
import { RunTrace, isRefused } from "../components/RunTrace";
import { SessionBar } from "../components/SessionBar";
import { SignalsPanel } from "../components/SignalsPanel";
import { Tabs, type TabDef } from "../components/Tabs";
import {
  ErrorAlert,
  Hash,
  KeyValueList,
  Loading,
  Panel,
  SpecChip,
  errorMessage,
} from "../components/primitives";
import { REPORT_FILE, saveText } from "../lib/download";
import { formatDateTime, plural } from "../lib/format";
import { caseStatusSpec, recommendationSpec } from "../lib/labels";
import { useSessionMode } from "../lib/SessionModeContext";
import { usePageTitle } from "../lib/usePageTitle";

/** Investigates an alert (or returns its existing case), then opens the case workspace. */
export function OpenAlertPage() {
  const { alertId = "" } = useParams();
  usePageTitle(`Opening ${alertId}`);
  const navigate = useNavigate();
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    api
      .createCase(alertId, controller.signal)
      .then((created) => {
        if (!controller.signal.aborted) {
          navigate(`/cases/${encodeURIComponent(created.case_id)}`, { replace: true });
        }
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason);
      });
    return () => controller.abort();
  }, [alertId, attempt, navigate]);

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb">
        <Link to="/alerts">Alerts</Link> / {alertId}
      </nav>
      {error ? (
        <ErrorAlert error={error} title="The alert could not be investigated">
          <button type="button" className="btn" onClick={() => setAttempt((value) => value + 1)}>
            Try again
          </button>
          <Link className="btn" to="/alerts">
            Back to the queue
          </Link>
        </ErrorAlert>
      ) : (
        <Loading
          label={`Investigating ${alertId}…`}
          detail="Gathering evidence with read-only tools, checking every statement against it, and applying the playbook. This can take a few seconds."
        />
      )}
    </div>
  );
}

function CaseHeader({ caseData }: { caseData: Case }) {
  return (
    <header className="case-header">
      <nav className="crumbs" aria-label="Breadcrumb">
        <Link to="/alerts">Alerts</Link> / {caseData.alert_id} / {caseData.case_id}
      </nav>
      <div className="case-header__title">
        <h1>Case {caseData.case_id}</h1>
        <SpecChip spec={caseStatusSpec(caseData.status)} />
        {caseData.recommendation ? (
          <span className="chip-row">
            <span className="muted">Advisory</span>
            <SpecChip spec={recommendationSpec(caseData.recommendation.action)} />
          </span>
        ) : null}
      </div>
      <KeyValueList
        items={[
          { label: "Alert", value: <code>{caseData.alert_id}</code> },
          { label: "Account", value: <code>{caseData.account_id}</code> },
          { label: "Opened", value: formatDateTime(caseData.created_at) },
          {
            label: "Playbook",
            value: (
              <>
                {caseData.playbook_id} {caseData.playbook_version}{" "}
                <Hash value={caseData.playbook_hash} length={8} />
              </>
            ),
          },
          { label: "Orchestrator", value: caseData.orchestrator },
          { label: "Evidence bundle", value: <Hash value={caseData.evidence_bundle_hash} /> },
        ]}
      />
    </header>
  );
}

function AtAGlance({ caseData }: { caseData: Case }) {
  const recommendation = caseData.recommendation;
  const report = caseData.narrative?.report;
  const signals = caseData.signals ?? [];
  const trace = caseData.run_trace ?? [];
  const refused = trace.filter(isRefused).length;
  const unevaluated = recommendation?.criteria_unevaluated ?? 0;
  return (
    <Panel title="At a glance" headingLevel={3}>
      <KeyValueList
        items={[
          {
            label: "Criteria met",
            value: recommendation
              ? `${recommendation.criteria_met} of ${recommendation.criteria_total}${unevaluated > 0 ? `, ${unevaluated} not evaluated` : ""}`
              : "n/a",
          },
          {
            label: "Claims verified",
            value: report
              ? `${report.accepted_claims} accepted, ${report.removed_claims} removed`
              : "n/a",
          },
          {
            label: "Signals triggered",
            value: `${signals.filter((signal) => signal.triggered).length} of ${signals.length}`,
          },
          { label: "Network findings", value: String((caseData.graph_findings ?? []).length) },
          { label: "Evidence items", value: String((caseData.evidence ?? []).length) },
          { label: "Tool calls", value: `${trace.length} made, ${refused} refused` },
        ]}
      />
    </Panel>
  );
}

function ReportExport({ caseData }: { caseData: Case }) {
  const [busy, setBusy] = useState<ReportFormat | null>(null);
  const [error, setError] = useState<unknown>(null);

  const download = async (format: ReportFormat) => {
    setBusy(format);
    setError(null);
    try {
      const text = await api.report(caseData.case_id, format);
      const file = REPORT_FILE[format];
      saveText(`finguard-${caseData.case_id}.${file.ext}`, text, file.mime);
    } catch (reason) {
      setError(reason);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Panel title="Case report" headingLevel={3}>
      <p className="muted">
        Download the case with its evidence, narrative, recommendation, decision and audit events.
      </p>
      <div className="btn-row">
        {(["md", "html", "json"] as const).map((format) => (
          <button
            type="button"
            className="btn"
            key={format}
            disabled={busy !== null}
            onClick={() => void download(format)}
          >
            {busy === format ? "Preparing…" : `Download ${format.toUpperCase()}`}
          </button>
        ))}
      </div>
      <ErrorAlert error={error} title="The report could not be downloaded" />
    </Panel>
  );
}

function FailedCase({
  caseData,
  retrying,
  error,
  onRetry,
}: {
  caseData: Case;
  retrying: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  return (
    <div className="alert alert--error" role="alert">
      <p className="alert__title">The investigation of this alert failed</p>
      <p>
        {caseData.failure_reason ?? "No reason was recorded."} No evidence or recommendation was
        produced, and the case cannot be decided. The failure is recorded in the audit trail.
      </p>
      {error ? <p>{errorMessage(error)}</p> : null}
      <div className="alert__actions">
        <button type="button" className="btn btn--primary" disabled={retrying} onClick={onRetry}>
          {retrying ? "Investigating again…" : "Retry the investigation"}
        </button>
      </div>
    </div>
  );
}

/** Keyed by case id, so moving between cases never shows or reuses the previous case's state. */
export function CasePage() {
  const { caseId = "" } = useParams();
  return <CaseWorkspace key={caseId} caseId={caseId} />;
}

function CaseWorkspace({ caseId }: { caseId: string }) {
  usePageTitle(`Case ${caseId}`);
  const { principal, isAnalyst } = useAuth();
  const { mode } = useSessionMode();
  const { refreshAudit } = useSystemStatus();
  const [caseData, setCaseData] = useState<Case | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<unknown>(null);
  const [auditKey, setAuditKey] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);

  // Only analysts have baseline sessions; everyone else always sees the FinGuard workspace.
  const sessionMode = isAnalyst ? mode : "poc";

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    api
      .getCase(caseId, controller.signal)
      .then(setCaseData)
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) {
          setCaseData(null);
          setError(reason);
        }
      });
    return () => controller.abort();
  }, [caseId, reloadKey]);

  const reload = useCallback(() => setReloadKey((key) => key + 1), []);

  const afterChange = useCallback(() => {
    setAuditKey((key) => key + 1);
    void refreshAudit();
  }, [refreshAudit]);

  const onDecided = useCallback(() => {
    reload();
    afterChange();
  }, [reload, afterChange]);

  const retry = useCallback(async () => {
    if (!caseData) return;
    setRetrying(true);
    setRetryError(null);
    try {
      setCaseData(await api.createCase(caseData.alert_id));
      afterChange();
    } catch (reason) {
      setRetryError(reason);
    } finally {
      setRetrying(false);
    }
  }, [caseData, afterChange]);

  const tabs = useMemo<TabDef[]>(() => {
    if (!caseData) return [];
    const evidence = caseData.evidence ?? [];
    const signals = caseData.signals ?? [];
    const findings = caseData.graph_findings ?? [];
    const passages = caseData.policy_passages ?? [];
    const trace = caseData.run_trace ?? [];
    return [
      {
        id: "overview",
        label: "Overview",
        content: (
          <div className="stack">
            <RecommendationPanel recommendation={caseData.recommendation} />
            <NarrativePanel narrative={caseData.narrative} />
          </div>
        ),
      },
      {
        id: "signals",
        label: `Signals (${signals.length})`,
        content: <SignalsPanel signals={signals} />,
      },
      {
        id: "network",
        label: `Network (${findings.length})`,
        content: <NetworkPanel graph={caseData.graph} findings={findings} />,
      },
      {
        id: "evidence",
        label: `Evidence (${evidence.length})`,
        content: (
          <Panel title="Evidence">
            <EvidenceList evidence={evidence} />
          </Panel>
        ),
      },
      {
        id: "policy",
        label: `Policy (${passages.length})`,
        content: <PolicyPanel passages={passages} />,
      },
      { id: "trace", label: `Run trace (${trace.length})`, content: <RunTrace trace={trace} /> },
      {
        id: "audit",
        label: "Audit trail",
        content: <AuditTrail caseId={caseData.case_id} refreshKey={auditKey} />,
      },
    ];
  }, [caseData, auditKey]);

  if (error) {
    return (
      <div className="page">
        <nav className="crumbs" aria-label="Breadcrumb">
          <Link to="/alerts">Alerts</Link> / {caseId}
        </nav>
        <ErrorAlert error={error} title="The case could not be loaded">
          <button type="button" className="btn" onClick={reload}>
            Try again
          </button>
          <Link className="btn" to="/alerts">
            Back to the queue
          </Link>
        </ErrorAlert>
      </div>
    );
  }

  if (!caseData) {
    return (
      <div className="page">
        <Loading label="Loading the case…" />
      </div>
    );
  }

  const failed = caseData.status === "failed";
  const baseline = sessionMode === "baseline" && isAnalyst && !failed;

  return (
    <div className="page">
      <CaseHeader caseData={caseData} />
      {isAnalyst ? <SessionBar caseData={caseData} mode={sessionMode} /> : null}
      {failed ? (
        <FailedCase
          caseData={caseData}
          retrying={retrying}
          error={retryError}
          onRetry={() => void retry()}
        />
      ) : null}

      <EvidenceProvider evidence={baseline ? [] : (caseData.evidence ?? [])}>
        <div className="case-layout">
          <div className="case-main">
            {baseline ? (
              <BaselinePanel accountId={caseData.account_id} />
            ) : failed ? null : (
              <Tabs label="Case sections" tabs={tabs} />
            )}
          </div>
          <aside className="case-side" aria-label="Decision and case summary">
            <div className="stack">
              {baseline ? (
                <p className="alert alert--info" role="status">
                  This is a baseline session, so the decision panel is hidden. Switch the session
                  mode back to &quot;With FinGuard&quot; to review and decide this case.
                </p>
              ) : (
                <>
                  <DecisionPanel
                    caseData={caseData}
                    principal={principal}
                    onDecided={onDecided}
                    onConflict={reload}
                  />
                  {failed ? null : <AtAGlance caseData={caseData} />}
                </>
              )}
              {failed ? null : <ReportExport caseData={caseData} />}
            </div>
          </aside>
        </div>
      </EvidenceProvider>
      <p className="muted">
        {plural((caseData.evidence ?? []).length, "evidence item")} collected. Recommendations are
        advisory; a human analyst makes every decision.
      </p>
    </div>
  );
}
