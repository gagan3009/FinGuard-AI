import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { api } from "../api/client";
import type { SystemStatus, VerificationResult } from "../api/types";
import { useAuth } from "./AuthContext";

export interface StatusContextValue {
  /** /health before sign-in, /api/status after. null while unknown or unreachable. */
  status: SystemStatus | null;
  loaded: boolean;
  /** Result of /api/audit/verify; null when not signed in or the role cannot verify. */
  audit: VerificationResult | null;
  auditError: string | null;
  /** Re-verify the audit chain, for example after a decision appended events. */
  refreshAudit: () => Promise<void>;
}

const StatusContext = createContext<StatusContextValue | null>(null);

export function StatusProvider({ children }: { children: ReactNode }) {
  const { phase, principal } = useAuth();
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [audit, setAudit] = useState<VerificationResult | null>(null);
  const [auditError, setAuditError] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const signedIn = phase === "signedIn";
  const identity = signedIn ? (principal?.principal_id ?? "") : "";

  const verify = useCallback(async (signal?: AbortSignal) => {
    try {
      const result = await api.verifyAudit(signal);
      if (!mounted.current || signal?.aborted) return;
      setAudit(result);
      setAuditError(null);
    } catch (error) {
      if (!mounted.current || signal?.aborted) return;
      setAudit(null);
      setAuditError(error instanceof Error ? error.message : "The audit chain could not be verified.");
    }
  }, []);

  useEffect(() => {
    if (phase === "restoring") return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoaded(false);
    void (async () => {
      let next: SystemStatus | null = null;
      try {
        next = signedIn ? await api.status(signal) : await api.health(signal);
      } catch {
        try {
          next = await api.health(signal);
        } catch {
          next = null;
        }
      }
      if (signal.aborted) return;
      setStatus(next);
      if (signedIn) {
        await verify(signal);
      } else {
        setAudit(null);
        setAuditError(null);
      }
      if (!signal.aborted) setLoaded(true);
    })();
    return () => controller.abort();
  }, [phase, identity, signedIn, verify]);

  const refreshAudit = useCallback(async () => {
    if (signedIn) await verify();
  }, [signedIn, verify]);

  const value = useMemo(
    () => ({ status, loaded, audit, auditError, refreshAudit }),
    [status, loaded, audit, auditError, refreshAudit],
  );
  return <StatusContext.Provider value={value}>{children}</StatusContext.Provider>;
}

export function useSystemStatus(): StatusContextValue {
  const value = useContext(StatusContext);
  if (!value) throw new Error("useSystemStatus must be used inside StatusProvider");
  return value;
}
