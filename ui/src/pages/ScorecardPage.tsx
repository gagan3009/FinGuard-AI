import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type { Scorecard } from "../api/types";
import { ScorecardView } from "../components/ScorecardView";
import { ErrorAlert, Loading } from "../components/primitives";
import { usePageTitle } from "../lib/usePageTitle";

export function ScorecardPage() {
  usePageTitle("Scorecard");
  const [card, setCard] = useState<Scorecard | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    api
      .scorecard(controller.signal)
      .then((result) => {
        setCard(result);
        setLoading(false);
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        setCard(null);
        setError(reason);
        setLoading(false);
      });
    return () => controller.abort();
  }, [reloadKey]);

  const reload = useCallback(() => setReloadKey((key) => key + 1), []);
  const missing = error instanceof ApiError && error.status === 404;

  return (
    <div className="page">
      <div className="page__head">
        <h1>Evaluation scorecard</h1>
        <p className="lead">
          How the workflow and its controls measured up against the proposed thresholds, on
          synthetic data.
        </p>
      </div>

      {loading ? <Loading label="Loading the scorecard…" /> : null}

      {missing ? (
        <div className="empty-state" role="status">
          <h2>No scorecard has been generated yet</h2>
          <p>
            The evaluation harness writes the scorecard. Generate it from the repository root
            with <code>python -m finguard.cli eval run</code>, then reload this page.
          </p>
          <button type="button" className="btn" onClick={reload}>
            Check again
          </button>
        </div>
      ) : null}

      {error && !missing ? (
        <ErrorAlert error={error} title="The scorecard could not be loaded">
          <button type="button" className="btn" onClick={reload}>
            Try again
          </button>
        </ErrorAlert>
      ) : null}

      {card ? <ScorecardView card={card} /> : null}
    </div>
  );
}
