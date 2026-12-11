import { useState } from "react";
import { api } from "../api/client";
import type { BaselineResponse, BaselineSystem } from "../api/types";
import { JsonView } from "./Disclosure";
import { ErrorAlert, Loading, Panel } from "./primitives";
import { Tabs } from "./Tabs";

const SYSTEMS: { id: BaselineSystem; label: string; help: string }[] = [
  { id: "kyc", label: "Customer (KYC)", help: "Customer profile and onboarding record." },
  { id: "transactions", label: "Transactions", help: "Transaction summary for the account." },
  { id: "devices", label: "Devices", help: "Devices linked to the account." },
  { id: "network", label: "Network", help: "Linked accounts and payees around the account." },
  { id: "policy", label: "Policy", help: "Policy search: type a few words, such as a typology." },
];

function Lookup({
  system,
  accountId,
  result,
  onResult,
}: {
  system: (typeof SYSTEMS)[number];
  accountId: string;
  result: BaselineResponse | undefined;
  onResult: (system: BaselineSystem, result: BaselineResponse) => void;
}) {
  const [account, setAccount] = useState(accountId);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const isPolicy = system.id === "policy";
  const valid = isPolicy ? query.trim().length >= 3 : account.trim().length > 0;

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      onResult(
        system.id,
        await api.baseline(
          system.id,
          isPolicy ? { query: query.trim() } : { accountId: account.trim() },
        ),
      );
    } catch (reason) {
      setError(reason);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <p className="muted">{system.help}</p>
      <form
        className="baseline-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (valid) void run();
        }}
      >
        <div className="field">
          <label htmlFor={`baseline-${system.id}`}>{isPolicy ? "Search text" : "Account id"}</label>
          {isPolicy ? (
            <input
              id={`baseline-${system.id}`}
              value={query}
              minLength={3}
              maxLength={200}
              onChange={(event) => setQuery(event.target.value)}
            />
          ) : (
            <input
              id={`baseline-${system.id}`}
              value={account}
              maxLength={64}
              onChange={(event) => setAccount(event.target.value)}
            />
          )}
        </div>
        <button type="submit" className="btn btn--primary" disabled={!valid || busy}>
          Look up
        </button>
      </form>
      <ErrorAlert error={error} title="The lookup failed" />
      {busy ? <Loading label="Looking up…" /> : null}
      {result ? (
        result.records.length === 0 ? (
          <p className="empty">This system returned no records.</p>
        ) : (
          <div className="baseline-records">
            {result.records.map((record, index) => (
              <JsonView
                key={index}
                value={record}
                label={`${system.label} record ${index + 1}`}
                defaultOpen
              />
            ))}
          </div>
        )
      ) : null}
    </div>
  );
}

/**
 * The siloed workflow an analyst follows without FinGuard: one system at a time, results are not
 * joined, nothing is summarised or checked. Used only for baseline-mode SME sessions.
 */
export function BaselinePanel({ accountId }: { accountId: string }) {
  const [results, setResults] = useState<Partial<Record<BaselineSystem, BaselineResponse>>>({});
  const onResult = (system: BaselineSystem, result: BaselineResponse) =>
    setResults((current) => ({ ...current, [system]: result }));
  return (
    <Panel title="Baseline: look up each system on its own">
      <p className="advisory-note">
        <strong>Baseline session.</strong> FinGuard&apos;s assembled evidence, narrative and
        recommendation are hidden. Query each source system separately, as an analyst does today,
        and join the results yourself. This is the comparison point for the time FinGuard saves.
      </p>
      <Tabs
        label="Source systems"
        tabs={SYSTEMS.map((system) => ({
          id: system.id,
          label: system.label,
          content: (
            <Lookup
              system={system}
              accountId={accountId}
              result={results[system.id]}
              onResult={onResult}
            />
          ),
        }))}
      />
    </Panel>
  );
}
