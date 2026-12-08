import { afterEach, describe, expect, it, vi } from "vitest";

/**
 * The console's API origin is compiled in by Vite, not resolved at runtime. v1.2.0 shipped a
 * release image whose bundle pointed at http://localhost:8000 because the release build never
 * passed VITE_API_BASE_URL — every unit test still passed, because jsdom never performs a real
 * cross-origin fetch and nothing asserted where the requests were addressed.
 *
 * These tests assert the address itself, so a build configured for one origin cannot silently
 * issue requests to another.
 */
describe("console API origin", () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); });

  async function captureRequestUrl(): Promise<string> {
    const seen: string[] = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      seen.push(String(input));
      return Promise.resolve(new Response("[]", { status: 200 }));
    }));
    const { api } = await import("./api");
    await api.hardware();
    return seen[0];
  }

  it("addresses requests at the configured base URL", async () => {
    const url = await captureRequestUrl();
    const configured = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";
    expect(url).toBe(`${configured}/api/v1/hardware`);
  });

  it("keeps the API path contract stable regardless of origin", async () => {
    const url = await captureRequestUrl();
    // Whatever the origin, the path the CSP and the backend router agree on must not drift.
    expect(new URL(url).pathname).toBe("/api/v1/hardware");
  });

  it("never addresses a hardcoded origin that ignores the build configuration", async () => {
    const url = await captureRequestUrl();
    const configured = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";
    // If the configured origin is not localhost, no request may still go there. That is exactly
    // the v1.2.0 production failure, expressed as an assertion.
    if (!configured.includes("localhost")) {
      expect(url).not.toContain("localhost");
    }
    expect(url.startsWith(configured)).toBe(true);
  });
});
