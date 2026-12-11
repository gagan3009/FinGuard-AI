import { useId, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { ChipSpec, Tone } from "../lib/labels";
import { shortHash } from "../lib/format";

interface ChipProps {
  tone?: Tone;
  /** Decorative; the text always carries the meaning. */
  glyph?: string;
  children: ReactNode;
  className?: string;
}

export function Chip({ tone = "muted", glyph, children, className }: ChipProps) {
  return (
    <span className={`chip chip--${tone}${className ? ` ${className}` : ""}`}>
      {glyph ? (
        <span className="chip__glyph" aria-hidden="true">
          {glyph}
        </span>
      ) : null}
      <span>{children}</span>
    </span>
  );
}

export function SpecChip({ spec, label }: { spec: ChipSpec; label?: string }) {
  return (
    <Chip tone={spec.tone} glyph={spec.glyph}>
      {label ?? spec.label}
    </Chip>
  );
}

/** A hash cut to a prefix. The full value is available on hover and in the exported report. */
export function Hash({ value, length = 12 }: { value: string | null | undefined; length?: number }) {
  return (
    <code className="hash" title={value ?? undefined}>
      {shortHash(value, length)}
    </code>
  );
}

export interface KeyValueItem {
  label: string;
  value: ReactNode;
}

export function KeyValueList({ items, className }: { items: KeyValueItem[]; className?: string }) {
  return (
    <dl className={`kv${className ? ` ${className}` : ""}`}>
      {items.map((item) => (
        <div className="kv__row" key={item.label}>
          <dt>{item.label}</dt>
          <dd>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Horizontal scrolling that keyboard users can reach. */
export function TableWrap({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="table-wrap" role="region" aria-label={label} tabIndex={0}>
      {children}
    </div>
  );
}

export function Loading({ label, detail }: { label: string; detail?: ReactNode }) {
  return (
    <div className="loading" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      <div>
        <p className="loading__label">{label}</p>
        {detail ? <p className="muted">{detail}</p> : null}
      </div>
    </div>
  );
}

export function errorMessage(error: unknown, fallback = "Something went wrong."): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

interface ErrorAlertProps {
  error: unknown;
  title?: string;
  children?: ReactNode;
}

export function ErrorAlert({ error, title = "Something went wrong", children }: ErrorAlertProps) {
  if (!error) return null;
  return (
    <div className="alert alert--error" role="alert">
      <p className="alert__title">{title}</p>
      <p>{typeof error === "string" ? error : errorMessage(error)}</p>
      {children ? <div className="alert__actions">{children}</div> : null}
    </div>
  );
}

interface PanelProps {
  title: ReactNode;
  children: ReactNode;
  headingLevel?: 2 | 3;
  actions?: ReactNode;
  className?: string;
  id?: string;
}

export function Panel({ title, children, headingLevel = 2, actions, className, id }: PanelProps) {
  const generated = useId();
  const headingId = `${id ?? generated}-heading`;
  const Heading = headingLevel === 2 ? "h2" : "h3";
  return (
    <section className={`panel${className ? ` ${className}` : ""}`} aria-labelledby={headingId} id={id}>
      <div className="panel__head">
        <Heading id={headingId} className="panel__title">
          {title}
        </Heading>
        {actions ? <div className="panel__actions">{actions}</div> : null}
      </div>
      {children}
    </section>
  );
}
