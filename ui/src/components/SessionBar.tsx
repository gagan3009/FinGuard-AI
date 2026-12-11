import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Case, TimingMode } from "../api/types";
import { formatClock } from "../lib/format";
import { MODE_LABEL } from "../lib/SessionModeContext";
import { ErrorAlert } from "./primitives";

interface SessionBarProps {
  caseData: Case;
  mode: TimingMode;
}

type Phase = "idle" | "running" | "done";

/**
 * Times an SME session for the "faster handling" KPI. The analyst starts the clock when they
 * open the case and stops it when they have enough context to decide. Both marks are recorded
 * on the case with the session mode, so baseline and FinGuard sessions are compared like for like.
 */
export function SessionBar({ caseData, mode }: SessionBarProps) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [elapsed, setElapsed] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const startedAt = useRef<number | null>(null);

  // A different case or mode is a different session.
  useEffect(() => {
    setPhase("idle");
    setElapsed(0);
    setError(null);
    startedAt.current = null;
  }, [caseData.case_id, mode]);

  useEffect(() => {
    if (phase !== "running") return undefined;
    const tick = window.setInterval(() => {
      if (startedAt.current !== null) setElapsed((Date.now() - startedAt.current) / 1000);
    }, 500);
    return () => window.clearInterval(tick);
  }, [phase]);

  const recorded = (caseData.timing_events ?? []).filter((event) => event.mode === mode).length;

  const mark = async (name: "case_opened" | "context_complete") => {
    setBusy(true);
    setError(null);
    try {
      await api.recordTiming(caseData.case_id, name, mode);
      if (name === "case_opened") {
        startedAt.current = Date.now();
        setElapsed(0);
        setPhase("running");
      } else {
        if (startedAt.current !== null) setElapsed((Date.now() - startedAt.current) / 1000);
        setPhase("done");
      }
    } catch (reason) {
      setError(reason);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="session-bar" aria-label="SME timing session">
      <strong>SME timing session: {MODE_LABEL[mode]}</strong>
      <span className="timer" role="timer" aria-label="Elapsed time">
        {formatClock(elapsed)}
      </span>
      {phase === "idle" ? (
        <button type="button" className="btn" disabled={busy} onClick={() => void mark("case_opened")}>
          Start timing
        </button>
      ) : null}
      {phase === "running" ? (
        <button
          type="button"
          className="btn btn--primary"
          disabled={busy}
          onClick={() => void mark("context_complete")}
        >
          Context complete
        </button>
      ) : null}
      {phase === "done" ? (
        <span role="status">Recorded: context complete after {formatClock(elapsed)}.</span>
      ) : null}
      <span className="muted">
        Start when you open the case; stop when you have the context you need to decide.{" "}
        {recorded > 0 ? `${recorded} timing marks already recorded in this mode.` : ""}
      </span>
      <ErrorAlert error={error} title="The timing mark was not recorded" />
    </section>
  );
}
