import { useEffect, useRef } from "react";

/**
 * Run `tick` every `intervalMs` while the tab is visible.
 *
 * A console tab left open in the background used to keep polling the control plane every few
 * seconds. Hidden tabs now pause, and the first visible moment refreshes at once so the operator
 * never looks at stale state.
 */
export function useVisiblePolling(tick: () => void, intervalMs: number, enabled = true): void {
  const latest = useRef(tick);
  latest.current = tick;

  useEffect(() => {
    if (!enabled) return undefined;
    let timer: number | undefined;
    const stop = () => {
      if (timer !== undefined) window.clearInterval(timer);
      timer = undefined;
    };
    const start = () => {
      if (timer === undefined) timer = window.setInterval(() => latest.current(), intervalMs);
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        stop();
      } else if (timer === undefined) {
        latest.current();
        start();
      }
    };
    if (document.visibilityState !== "hidden") start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [enabled, intervalMs]);
}
