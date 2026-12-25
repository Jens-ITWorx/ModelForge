import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TroubleshootingPanel } from "./TroubleshootingPanel";

function mockReads(role: "viewer" | "operator" | "admin", failedPath?: string, rejectedPath?: string) {
  const fetcher = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname;
    if (rejectedPath && path.endsWith(rejectedPath)) {
      return Promise.reject(new Error("raw backend body contained bearer-secret-must-not-render"));
    }
    if (failedPath && path.endsWith(failedPath)) {
      return Promise.resolve(new Response(JSON.stringify({ error: {
        code: "DEPENDENCY_UNAVAILABLE", message: "Capacity source unavailable", correlation_id: "capacity-read-42", details: {},
      } }), { status: 503 }));
    }
    let payload: unknown = [];
    if (path.endsWith("/operator/identity")) payload = {
      subject: "operator-test", role, authentication_method: "managed", credential_id: "credential-1",
      credential_expires_at: null, server_time: "2026-09-22T00:00:00Z", console_lock_after_seconds: 900,
    };
    else if (path.endsWith("/hardware")) payload = { overview: { status: "unknown", inventory_state: "unknown", node_count: 0, accelerator_count: 0 }, nodes: [] };
    else if (path.endsWith("/configuration/secret-slots")) payload = {
      slot: { slot: "huggingface_control_plane", revision: 1, source: "deployment", state: "deployment", configured: true,
        consumer: "huggingface_control_plane_metadata", application_mode: "new_requests", root_key_available: false,
        candidate_version: null, active_version: null, node_credentials_managed: false, versions: [] }, deployment_secrets: [],
    };
    else if (path.endsWith("/admin/recovery/dashboard")) payload = {
      observed_at: "2026-09-22T00:00:00Z", point_in_time_support: "NOT_SUPPORTED", backup_states: {},
      verified_backup_count: 0, stale_backup: false, backup_staleness_threshold_seconds: 86400,
      protected_asset_count: 0, unprotected_assets: [], readiness: [], coverage_ratio: 0,
      estimated_protected_bytes: 0, estimated_rehydratable_bytes: 0,
    };
    return Promise.resolve(new Response(JSON.stringify(payload), { status: 200 }));
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("TroubleshootingPanel", () => {
  it("renders typed evidence as findings and makes read-only requests", async () => {
    const fetcher = mockReads("admin");
    render(<TroubleshootingPanel token="operator-test" />);

    expect(await screen.findByText("Probleem waargenomen")).toBeInTheDocument();
    expect(screen.getByText(/Geen bevinding is geen bewijs van gezondheid/)).toBeInTheDocument();
    expect(screen.getByText("Er zijn geen rekennoderecords teruggegeven; bereikbaarheid kan niet worden afgeleid.")).toBeInTheDocument();
    expect(screen.getByText("Hersteldashboard: er is geen geverifieerde back-up geregistreerd.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Runbook mislukte back-up" })).toHaveAttribute(
      "href", expect.stringContaining("RUNBOOK_BACKUP_FAILURE.md"),
    );
    expect(fetcher.mock.calls.every(([, init]) => !init?.method || init.method === "GET")).toBe(true);
  });

  it("does not request admin-only evidence for a non-admin session", async () => {
    const fetcher = mockReads("operator");
    render(<TroubleshootingPanel token="operator-test" />);

    expect((await screen.findAllByText("Onbekend")).length).toBeGreaterThan(0);
    const paths = fetcher.mock.calls.map(([input]) => new URL(String(input)).pathname);
    expect(paths.some((path) => path.startsWith("/api/v1/admin/"))).toBe(false);
    expect(paths.some((path) => path.endsWith("/operator/identity"))).toBe(true);
    expect(fetcher.mock.calls.every(([, init]) => !init?.method || init.method === "GET")).toBe(true);
  });

  it("shows a failed read's typed error and correlation while keeping its diagnosis unknown", async () => {
    mockReads("admin", "/admin/operations/capacity");
    render(<TroubleshootingPanel token="operator-test" />);

    const capacityCard = await screen.findByText("Capaciteit en planner");
    const card = capacityCard.closest("article");
    expect(card).toHaveTextContent("Onbekend");
    expect(card).toHaveTextContent("error_code=DEPENDENCY_UNAVAILABLE");
    expect(card).toHaveTextContent("correlation_id=capacity-read-42");
    expect(card).toHaveTextContent("er wordt geen status afgeleid");
  });

  it("does not expose raw read errors or response details", async () => {
    mockReads("admin", undefined, "/admin/operations/capacity");
    render(<TroubleshootingPanel token="operator-test" />);

    const capacityCard = await screen.findByText("Capaciteit en planner");
    const card = capacityCard.closest("article");
    expect(card).toHaveTextContent("Onbekend");
    expect(card).toHaveTextContent("er wordt geen status afgeleid");
    expect(card).not.toHaveTextContent("bearer-secret-must-not-render");
    expect(card).not.toHaveTextContent("raw backend body");
  });
});
