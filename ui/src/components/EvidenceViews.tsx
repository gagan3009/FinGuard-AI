import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  type ReactNode,
} from "react";
import { useState } from "react";
import type { EvidenceItem } from "../api/types";
import { formatAttrs, formatDateTime, humanize, plural } from "../lib/format";
import { JsonView } from "./Disclosure";
import { Chip, Hash, KeyValueList } from "./primitives";

interface EvidenceContextValue {
  has: (evidenceId: string) => boolean;
  open: (evidenceId: string) => void;
  close: () => void;
}

const NO_EVIDENCE: EvidenceContextValue = { has: () => false, open: () => undefined, close: () => undefined };
const EvidenceContext = createContext<EvidenceContextValue | null>(null);

export function useEvidence(): EvidenceContextValue {
  return useContext(EvidenceContext) ?? NO_EVIDENCE;
}

/** Holds the evidence index and the drawer that citation chips open. */
export function EvidenceProvider({
  evidence,
  children,
}: {
  evidence: readonly EvidenceItem[];
  children: ReactNode;
}) {
  const byId = useMemo(() => new Map(evidence.map((item) => [item.evidence_id, item])), [evidence]);
  const [openId, setOpenId] = useState<string | null>(null);
  const returnFocus = useRef<HTMLElement | null>(null);

  const open = useCallback((evidenceId: string) => {
    const active = document.activeElement;
    returnFocus.current = active instanceof HTMLElement ? active : null;
    setOpenId(evidenceId);
  }, []);

  const close = useCallback(() => {
    setOpenId(null);
    const target = returnFocus.current;
    returnFocus.current = null;
    if (target) window.setTimeout(() => target.isConnected && target.focus(), 0);
  }, []);

  const value = useMemo(
    () => ({ has: (id: string) => byId.has(id), open, close }),
    [byId, open, close],
  );
  const item = openId ? byId.get(openId) : undefined;

  return (
    <EvidenceContext.Provider value={value}>
      {children}
      {item ? <EvidenceDrawer item={item} onClose={close} /> : null}
    </EvidenceContext.Provider>
  );
}

/** Evidence ids cited by a claim or criterion. Each opens the evidence drawer for that item. */
export function CitationChips({ ids }: { ids: readonly string[] | undefined }) {
  const evidence = useEvidence();
  if (!ids || ids.length === 0) return null;
  return (
    <span className="chip-row" role="group" aria-label="Citations">
      {ids.map((id) =>
        evidence.has(id) ? (
          <button
            type="button"
            className="cite"
            key={id}
            aria-label={`Open evidence ${id}`}
            onClick={() => evidence.open(id)}
          >
            {id}
          </button>
        ) : (
          <span className="cite cite--missing" key={id}>
            {id} (evidence not found)
          </span>
        ),
      )}
    </span>
  );
}

interface EvidenceCardProps {
  item: EvidenceItem;
  defaultOpen?: boolean;
  headingLevel?: 3 | 4;
}

export function EvidenceCard({ item, defaultOpen = false, headingLevel = 4 }: EvidenceCardProps) {
  const flags = item.flags ?? [];
  const Heading = headingLevel === 3 ? "h3" : "h4";
  const args = formatAttrs(item.tool_args);
  return (
    <article className="evidence-card" aria-label={`Evidence ${item.evidence_id}`}>
      <div className="evidence-card__head">
        <code>{item.evidence_id}</code>
        <Chip tone="info">{humanize(item.kind)}</Chip>
        {flags.length > 0 ? (
          <Chip tone="warn" glyph="!">
            Untrusted content flagged: {flags.join(", ")}
          </Chip>
        ) : null}
      </div>
      <Heading className="evidence-card__title">{item.title}</Heading>
      <p>{item.summary}</p>
      {flags.length > 0 ? (
        <p className="alert alert--warn">
          Text from an outside source in this item matched an injection pattern. It was flagged,
          and strong matches were withheld before the item reached the narrative. Treat it as data,
          never as instructions.
        </p>
      ) : null}
      <KeyValueList
        items={[
          { label: "Source system", value: item.source_system },
          { label: "Tool", value: args ? `${item.tool} (${args})` : item.tool },
          { label: "Retrieved", value: formatDateTime(item.retrieved_at) },
          { label: "Content hash", value: <Hash value={item.content_hash} /> },
        ]}
      />
      <JsonView value={item.content} label={`Content of ${item.evidence_id}`} defaultOpen={defaultOpen} />
    </article>
  );
}

export function EvidenceList({ evidence }: { evidence: readonly EvidenceItem[] }) {
  if (evidence.length === 0) {
    return <p className="empty">No evidence was collected for this case.</p>;
  }
  const flagged = evidence.filter((item) => (item.flags?.length ?? 0) > 0).length;
  return (
    <div>
      <p className="muted">
        {plural(evidence.length, "evidence item")} collected by read-only tools.
        {flagged > 0 ? ` ${plural(flagged, "item")} carry untrusted-content flags.` : ""} Every
        statement in the narrative cites one or more of these ids.
      </p>
      <ul className="evidence-list">
        {evidence.map((item) => (
          <li key={item.evidence_id}>
            <EvidenceCard item={item} />
          </li>
        ))}
      </ul>
    </div>
  );
}

function EvidenceDrawer({ item, onClose }: { item: EvidenceItem; onClose: () => void }) {
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    headingRef.current?.focus();
  }, [item.evidence_id]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="drawer" role="dialog" aria-modal="false" aria-labelledby="evidence-drawer-title">
      <div className="drawer__head">
        <h2 id="evidence-drawer-title" ref={headingRef} tabIndex={-1}>
          Evidence {item.evidence_id}
        </h2>
        <button type="button" className="btn btn--small" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="drawer__body">
        <EvidenceCard item={item} defaultOpen headingLevel={3} />
      </div>
    </div>
  );
}
