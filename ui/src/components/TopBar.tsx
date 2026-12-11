import { NavLink } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { AuditBadge, SyntheticBadge } from "./Badges";
import { ModeSwitch } from "./ModeSwitch";

export function TopBar() {
  const { phase, principal, isAnalyst, signOut } = useAuth();
  const signedIn = phase === "signedIn" && principal;
  return (
    <header className="topbar">
      <div className="topbar__row">
        <div className="brand">
          <span className="brand__name">FinGuard AI</span>
          <span className="brand__sub">Case workspace</span>
        </div>
        <div className="topbar__badges" aria-label="System status">
          <SyntheticBadge />
          <AuditBadge />
        </div>
        {signedIn ? (
          <div className="topbar__user">
            <span className="topbar__who">
              <span className="topbar__name">{principal.display_name}</span>
              <span className="topbar__role">
                {principal.roles.join(", ")} ({principal.kind})
              </span>
            </span>
            <button type="button" className="btn btn--small" onClick={() => signOut()}>
              Sign out
            </button>
          </div>
        ) : null}
      </div>
      {signedIn ? (
        <div className="topbar__row topbar__row--sub">
          <nav aria-label="Main" className="topbar__nav">
            <NavLink to="/alerts" className="navlink">
              Alerts
            </NavLink>
            <NavLink to="/scorecard" className="navlink">
              Scorecard
            </NavLink>
          </nav>
          {isAnalyst ? <ModeSwitch /> : null}
        </div>
      ) : null}
    </header>
  );
}
