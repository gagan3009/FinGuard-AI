import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import type { TimingMode } from "../api/types";
import { MODE_KEY, storageGet, storageSet } from "./storage";

interface SessionModeValue {
  mode: TimingMode;
  setMode: (mode: TimingMode) => void;
}

const SessionModeContext = createContext<SessionModeValue | null>(null);

export const MODE_LABEL: Record<TimingMode, string> = {
  poc: "With FinGuard",
  baseline: "Baseline",
};

function readMode(): TimingMode {
  return storageGet(MODE_KEY) === "baseline" ? "baseline" : "poc";
}

/** The SME-session mode, kept for the browser session so a reload does not change it. */
export function SessionModeProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<TimingMode>(readMode);
  const setMode = useCallback((next: TimingMode) => {
    storageSet(MODE_KEY, next);
    setModeState(next);
  }, []);
  const value = useMemo(() => ({ mode, setMode }), [mode, setMode]);
  return <SessionModeContext.Provider value={value}>{children}</SessionModeContext.Provider>;
}

export function useSessionMode(): SessionModeValue {
  const value = useContext(SessionModeContext);
  if (!value) throw new Error("useSessionMode must be used inside SessionModeProvider");
  return value;
}
