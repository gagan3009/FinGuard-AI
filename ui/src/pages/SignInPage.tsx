import { useEffect, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { api } from "../api/client";
import type { Principal, Role } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Chip, ErrorAlert, Loading } from "../components/primitives";
import { usePageTitle } from "../lib/usePageTitle";

const ROLE_BLURB: Record<Role, string> = {
  analyst:
    "Investigates alerts, records decisions, runs SME timing sessions and reads the scorecard.",
  auditor: "Read-only: cases, the audit trail, the audit-chain check and the scorecard.",
  agent: "Service principal: can open cases but can never record a decision.",
};

export function SignInPage() {
  usePageTitle("Sign in");
  const { phase, notice, signIn } = useAuth();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/alerts";
  const [users, setUsers] = useState<Principal[] | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [busyUser, setBusyUser] = useState<string | null>(null);
  const [signInError, setSignInError] = useState<unknown>(null);

  useEffect(() => {
    const controller = new AbortController();
    api
      .devUsers(controller.signal)
      .then(setUsers)
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setLoadError(error);
      });
    return () => controller.abort();
  }, []);

  if (phase === "signedIn") return <Navigate to={from} replace />;

  const choose = async (user: Principal) => {
    setBusyUser(user.principal_id);
    setSignInError(null);
    try {
      await signIn(user.principal_id);
    } catch (error) {
      setSignInError(error);
      setBusyUser(null);
    }
  };

  return (
    <div className="page page--narrow">
      <h1>Sign in</h1>
      <p className="lead">
        FinGuard AI is an investigation accelerator for financial-crime cases. It works on
        synthetic data only, and every recommendation is advisory: a human analyst decides.
      </p>
      {notice ? (
        <div className="alert alert--warn" role="status">
          <p>{notice}</p>
        </div>
      ) : null}
      <ErrorAlert error={signInError} title="Sign-in failed" />
      <section aria-labelledby="dev-users-heading" className="panel">
        <h2 id="dev-users-heading" className="panel__title">
          Development users
        </h2>
        <p className="muted">
          Development sign-in has no passwords and is only available in the dev environment.
        </p>
        {phase === "restoring" ? <Loading label="Restoring your session…" /> : null}
        {!users && !loadError ? <Loading label="Loading development users…" /> : null}
        {loadError ? (
          <ErrorAlert
            error={loadError}
            title="Development sign-in is not available"
          />
        ) : null}
        {users ? (
          <ul className="user-list">
            {users.map((user) => (
              <li className="user-card" key={user.principal_id}>
                <div>
                  <p className="user-card__name">{user.display_name}</p>
                  <p className="muted">
                    <code>{user.principal_id}</code> · {user.kind}
                  </p>
                  <p className="chip-row">
                    {user.roles.map((role) => (
                      <Chip key={role} tone={role === "analyst" ? "info" : "muted"}>
                        {role}
                      </Chip>
                    ))}
                  </p>
                  <p className="muted">{user.roles.map((role) => ROLE_BLURB[role]).join(" ")}</p>
                </div>
                <button
                  type="button"
                  className="btn btn--primary"
                  disabled={busyUser !== null}
                  aria-label={`Sign in as ${user.display_name}`}
                  onClick={() => void choose(user)}
                >
                  {busyUser === user.principal_id ? "Signing in…" : "Sign in"}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        <p className="visually-hidden" role="status" aria-live="polite">
          {busyUser ? `Signing in as ${busyUser}` : ""}
        </p>
      </section>
    </div>
  );
}
