import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import { AlertTriangle, X } from "lucide-react";

/**
 * The console's single guarded-destructive-action surface. Every destructive operator action uses
 * this dialog so identity, impact and acknowledgement are presented the same way everywhere, and so
 * focus containment, Escape dismissal and focus restoration are implemented once rather than per
 * call site. Native `window.confirm` is deliberately not used: it cannot carry impact evidence, it
 * ignores the design system, and it cannot honour reduced-motion or forced-colours.
 */
export type SafetyFact = { label: string; value: string };

export function SafetyDialog({
  idPrefix, eyebrow, title, subject, description, facts, acknowledgement, confirmLabel, confirmIcon,
  acknowledged, onAcknowledgedChange, pending = false, errorTitle, error, errorExtra, extra,
  closeLabel, onCancel, onConfirm,
}: {
  idPrefix: string;
  eyebrow: string;
  title: string;
  subject: string;
  description: string;
  facts?: SafetyFact[];
  acknowledgement: string;
  confirmLabel: string;
  confirmIcon?: ReactNode;
  acknowledged: boolean;
  onAcknowledgedChange: (value: boolean) => void;
  pending?: boolean;
  errorTitle?: string;
  error?: string | null;
  errorExtra?: ReactNode;
  extra?: ReactNode;
  closeLabel: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const dialogRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const invokerRef = useRef<HTMLElement | null>(null);
  const titleId = `${idPrefix}-title`;
  const impactId = `${idPrefix}-impact`;

  useEffect(() => {
    invokerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    window.requestAnimationFrame(() => closeRef.current?.focus());
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") onCancel();
      if (event.key === "Tab") {
        const focusable = dialogRef.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled])');
        if (!focusable?.length) return;
        const first = focusable[0]; const last = focusable[focusable.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      // Focus returns to whatever opened the dialog, so a keyboard operator is never dropped at the
      // top of the document after cancelling or completing a guarded action.
      window.requestAnimationFrame(() => invokerRef.current?.focus());
    };
    // The dialog is mounted only while a guarded action is pending, so this runs once per opening.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return <div className="safety-scrim" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !pending) onCancel(); }}>
    <section ref={dialogRef} className="safety-dialog" role="alertdialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={impactId}>
      <div className="safety-title">
        <span><AlertTriangle size={18} /></span>
        <div><span className="eyebrow">{eyebrow}</span><h2 id={titleId}>{title}</h2></div>
        <button ref={closeRef} onClick={onCancel} disabled={pending} aria-label={closeLabel}><X size={16} /></button>
      </div>
      <div id={impactId} className="safety-impact">
        <strong>{subject}</strong>
        <p>{description}</p>
        {facts?.length ? <dl>{facts.map((fact) => <div key={fact.label}><dt>{fact.label}</dt><dd>{fact.value}</dd></div>)}</dl> : null}
        {extra}
      </div>
      <label className="safety-confirm">
        <input type="checkbox" checked={acknowledged} disabled={pending} onChange={(event) => onAcknowledgedChange(event.target.checked)} />
        <span>{acknowledgement}</span>
      </label>
      {error ? <div className="error-banner" role="alert"><strong>{errorTitle ?? "Actie geblokkeerd"}</strong><span>{error}</span>{errorExtra}</div> : null}
      <div className="safety-actions">
        <button onClick={onCancel} disabled={pending}>Annuleren</button>
        <button className="danger" disabled={!acknowledged || pending} onClick={onConfirm}>{confirmIcon}{pending ? "Bezig…" : confirmLabel}</button>
      </div>
    </section>
  </div>;
}
