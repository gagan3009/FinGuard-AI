import { useAuth } from "../auth/AuthContext";
import { useSystemStatus } from "../auth/StatusContext";
import { Chip } from "./primitives";

/** Never hidden: when the origin of the data is unknown the badge says so. */
export function SyntheticBadge() {
  const { status, loaded } = useSystemStatus();
  if (status?.synthetic === true) {
    return (
      <Chip tone="warn" glyph="◆" className="badge badge--synthetic">
        SYNTHETIC DATA
      </Chip>
    );
  }
  if (status?.synthetic === false) {
    return (
      <Chip tone="bad" glyph="!" className="badge badge--synthetic">
        NON-SYNTHETIC DATA
      </Chip>
    );
  }
  return (
    <Chip tone="warn" glyph="?" className="badge badge--synthetic">
      {loaded ? "DATA ORIGIN UNKNOWN" : "CHECKING DATA ORIGIN"}
    </Chip>
  );
}

export function AuditBadge() {
  const { phase } = useAuth();
  const { status, audit, loaded } = useSystemStatus();
  const valid = audit ? audit.valid : status?.audit_valid;
  const events = audit ? ` (${audit.events_checked} events)` : "";
  if (valid === true) {
    return (
      <Chip tone="ok" glyph="✓" className="badge">
        AUDIT CHAIN VALID{events}
      </Chip>
    );
  }
  if (valid === false) {
    return (
      <Chip tone="bad" glyph="✕" className="badge">
        AUDIT CHAIN INVALID{events}
      </Chip>
    );
  }
  return (
    <Chip tone="muted" glyph="–" className="badge">
      {phase === "signedIn" && loaded ? "AUDIT CHAIN NOT VERIFIED" : "AUDIT CHAIN NOT CHECKED"}
    </Chip>
  );
}

/** Shown under the top bar whenever verification fails, on every screen. */
export function AuditBanner() {
  const { audit } = useSystemStatus();
  if (!audit || audit.valid) return null;
  return (
    <div className="banner banner--bad" role="alert">
      <strong>The audit chain failed verification.</strong>{" "}
      {audit.detail ? <span>{audit.detail} </span> : null}
      {audit.first_bad_seq != null ? <span>First bad event: {audit.first_bad_seq}. </span> : null}
      Do not rely on case records until this is investigated.
    </div>
  );
}
