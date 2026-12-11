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
import { api, setAuthToken, setUnauthorizedHandler } from "../api/client";
import type { Principal } from "../api/types";
import { isAnalyst as hasAnalystRole } from "../lib/decision";
import { TOKEN_KEY, storageGet, storageRemove, storageSet } from "../lib/storage";

type AuthPhase = "restoring" | "signedOut" | "signedIn";

interface AuthState {
  phase: AuthPhase;
  token: string | null;
  principal: Principal | null;
}

export interface AuthContextValue extends AuthState {
  /** Holds the analyst role: the role that records timings and runs baseline lookups. */
  isAnalyst: boolean;
  /** Why the user was signed out, when it was not their own action. */
  notice: string | null;
  signIn: (userId: string) => Promise<Principal>;
  signOut: (notice?: string) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function initialState(): AuthState {
  const token = storageGet(TOKEN_KEY);
  // The client must hold the token before any child effect issues a request.
  setAuthToken(token);
  return token
    ? { phase: "restoring", token, principal: null }
    : { phase: "signedOut", token: null, principal: null };
}

const SIGNED_OUT: AuthState = { phase: "signedOut", token: null, principal: null };

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>(initialState);
  const [notice, setNotice] = useState<string | null>(null);

  const signOut = useCallback((reason?: string) => {
    setAuthToken(null);
    storageRemove(TOKEN_KEY);
    setState(SIGNED_OUT);
    setNotice(reason ?? null);
  }, []);

  const signOutRef = useRef(signOut);
  signOutRef.current = signOut;

  useEffect(() => {
    setUnauthorizedHandler(() =>
      signOutRef.current("Your session has expired or is no longer valid. Sign in again."),
    );
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    if (state.phase !== "restoring") return;
    const controller = new AbortController();
    api
      .me(controller.signal)
      .then((principal) => {
        setState((current) =>
          current.phase === "restoring" ? { ...current, phase: "signedIn", principal } : current,
        );
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        signOutRef.current(
          error instanceof Error ? error.message : "Your session could not be restored.",
        );
      });
    return () => controller.abort();
  }, [state.phase]);

  const signIn = useCallback(async (userId: string) => {
    setAuthToken(null);
    const { token, principal } = await api.devToken(userId);
    setAuthToken(token);
    storageSet(TOKEN_KEY, token);
    setState({ phase: "signedIn", token, principal });
    setNotice(null);
    return principal;
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({ ...state, isAnalyst: hasAnalystRole(state.principal), notice, signIn, signOut }),
    [state, notice, signIn, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
