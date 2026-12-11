import { useEffect, useRef, type ReactNode } from "react";
import { HashRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { StatusProvider } from "./auth/StatusContext";
import { AuditBanner } from "./components/Badges";
import { Loading } from "./components/primitives";
import { TopBar } from "./components/TopBar";
import { SessionModeProvider } from "./lib/SessionModeContext";
import { AlertsPage } from "./pages/AlertsPage";
import { CasePage, OpenAlertPage } from "./pages/CasePage";
import { ScorecardPage } from "./pages/ScorecardPage";
import { SignInPage } from "./pages/SignInPage";

function RequireAuth({ children }: { children: ReactNode }) {
  const { phase } = useAuth();
  const location = useLocation();
  if (phase === "restoring") {
    return (
      <div className="page">
        <Loading label="Restoring your session…" />
      </div>
    );
  }
  if (phase === "signedOut") {
    return <Navigate to="/signin" replace state={{ from: location.pathname }} />;
  }
  return <>{children}</>;
}

/** Moves focus to the new page on navigation so keyboard and screen-reader users notice it. */
function useFocusOnNavigation(mainRef: React.RefObject<HTMLElement>) {
  const { pathname } = useLocation();
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    mainRef.current?.focus({ preventScroll: false });
  }, [pathname, mainRef]);
}

function Shell() {
  const mainRef = useRef<HTMLElement>(null);
  useFocusOnNavigation(mainRef);
  return (
    <>
      <a
        className="skip-link"
        href="#main"
        onClick={(event) => {
          // A hash router owns location.hash, so the skip link moves focus instead of navigating.
          event.preventDefault();
          mainRef.current?.focus();
        }}
      >
        Skip to main content
      </a>
      <TopBar />
      <AuditBanner />
      <main id="main" ref={mainRef} tabIndex={-1} className="main">
        <Routes>
          <Route path="/signin" element={<SignInPage />} />
          <Route
            path="/alerts"
            element={
              <RequireAuth>
                <AlertsPage />
              </RequireAuth>
            }
          />
          <Route
            path="/alerts/:alertId"
            element={
              <RequireAuth>
                <OpenAlertPage />
              </RequireAuth>
            }
          />
          <Route
            path="/cases/:caseId"
            element={
              <RequireAuth>
                <CasePage />
              </RequireAuth>
            }
          />
          <Route
            path="/scorecard"
            element={
              <RequireAuth>
                <ScorecardPage />
              </RequireAuth>
            }
          />
          <Route path="*" element={<Navigate to="/alerts" replace />} />
        </Routes>
      </main>
      <footer className="footer">
        <p>
          FinGuard AI case workspace. Synthetic data only. Recommendations are advisory; a human
          analyst makes every decision.
        </p>
      </footer>
    </>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <StatusProvider>
        <SessionModeProvider>
          <HashRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
            <Shell />
          </HashRouter>
        </SessionModeProvider>
      </StatusProvider>
    </AuthProvider>
  );
}
