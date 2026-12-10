import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useVisiblePolling } from "./useVisiblePolling";

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("useVisiblePolling", () => {
  beforeEach(() => { vi.useFakeTimers(); setVisibility("visible"); });
  afterEach(() => { vi.useRealTimers(); setVisibility("visible"); });

  it("polls while visible, pauses while hidden and refreshes at once on return", () => {
    const tick = vi.fn();
    renderHook(() => useVisiblePolling(tick, 1000));

    vi.advanceTimersByTime(3000);
    expect(tick).toHaveBeenCalledTimes(3);

    setVisibility("hidden");
    vi.advanceTimersByTime(10_000);
    expect(tick).toHaveBeenCalledTimes(3);

    setVisibility("visible");
    expect(tick).toHaveBeenCalledTimes(4);
    vi.advanceTimersByTime(1000);
    expect(tick).toHaveBeenCalledTimes(5);
  });

  it("does nothing while disabled and stops on unmount", () => {
    const tick = vi.fn();
    const { rerender, unmount } = renderHook(({ enabled }) => useVisiblePolling(tick, 1000, enabled), {
      initialProps: { enabled: false },
    });
    vi.advanceTimersByTime(5000);
    expect(tick).not.toHaveBeenCalled();

    rerender({ enabled: true });
    vi.advanceTimersByTime(1000);
    expect(tick).toHaveBeenCalledTimes(1);

    unmount();
    vi.advanceTimersByTime(5000);
    expect(tick).toHaveBeenCalledTimes(1);
  });
});
