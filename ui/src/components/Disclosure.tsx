import { useId, useState, type ReactNode } from "react";
import { prettyJson } from "../lib/format";

interface DisclosureProps {
  summary: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
  className?: string;
}

/** A button-controlled collapsible region. Children are only rendered while it is open. */
export function Disclosure({ summary, children, defaultOpen = false, className }: DisclosureProps) {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = useId();
  return (
    <div className={`disclosure${className ? ` ${className}` : ""}`}>
      <button
        type="button"
        className="disclosure__toggle"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="disclosure__icon" aria-hidden="true">
          {open ? "▾" : "▸"}
        </span>
        <span>{summary}</span>
      </button>
      <div id={bodyId} className="disclosure__body" hidden={!open}>
        {open ? children : null}
      </div>
    </div>
  );
}

interface JsonViewProps {
  value: unknown;
  /** Names the content, for the toggle and the region. */
  label: string;
  defaultOpen?: boolean;
}

/** Read-only, formatted JSON. React renders the text, so embedded markup stays inert. */
export function JsonView({ value, label, defaultOpen = false }: JsonViewProps) {
  return (
    <Disclosure summary={`${label} (JSON)`} defaultOpen={defaultOpen}>
      <pre className="json" tabIndex={0} aria-label={`${label}, read-only JSON`}>
        {prettyJson(value)}
      </pre>
    </Disclosure>
  );
}
