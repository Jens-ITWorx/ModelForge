import { useEffect, useRef, useState, type ReactNode } from "react";

/** Motion is allowed unless the operator paused it or the system asks for reduced motion. */
export function motionAllowed(): boolean {
  if (typeof document === "undefined") return false;
  if (document.documentElement.dataset.motion === "off") return false;
  try { return !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches; } catch { return true; }
}

/**
 * Keeps a closing element mounted for its exit animation. Returns the value to render (the
 * last non-null value while leaving) and whether it is leaving. Without motion it unmounts at once.
 */
export function usePresence<T>(value: T | null, ms = 140): { shown: T | null; leaving: boolean } {
  const [lingering, setLingering] = useState<T | null>(null);
  const last = useRef<T | null>(value);
  useEffect(() => {
    if (value !== null) { last.current = value; setLingering(null); return; }
    const previous = last.current;
    last.current = null;
    if (previous === null || !motionAllowed()) return;
    setLingering(previous);
    const timer = window.setTimeout(() => setLingering(null), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return value !== null ? { shown: value, leaving: false } : { shown: lingering, leaving: lingering !== null };
}

/** Renders a value and lets it glow once when it changes after the first render. */
export function Tick({ value, children, className }: { value: unknown; children?: ReactNode; className?: string }) {
  const previous = useRef(value);
  const [generation, setGeneration] = useState(0);
  useEffect(() => {
    if (Object.is(previous.current, value)) return;
    previous.current = value;
    if (motionAllowed()) setGeneration((count) => count + 1);
  }, [value]);
  return <span key={generation} className={[className, generation ? "tick" : null].filter(Boolean).join(" ") || undefined}>{children ?? String(value)}</span>;
}

/** Ids seen in an earlier render; anything new after the first render counts as fresh. */
export function useFreshIds(ids: string[]): Set<string> {
  const seen = useRef<Set<string> | null>(null);
  const [fresh, setFresh] = useState<Set<string>>(() => new Set());
  const key = ids.join("|");
  useEffect(() => {
    const current = new Set(ids);
    if (seen.current) {
      const added = ids.filter((id) => !seen.current!.has(id));
      setFresh(added.length && motionAllowed() ? new Set(added) : new Set());
    }
    seen.current = current;
    // `key` captures the list content; the array identity changes every render.
  }, [key]);
  return fresh;
}
