import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { OperationsWorkspace } from "./OperationsWorkspace";

const alert = {
  id: "alert-1", rule_id: "rule-1", fingerprint: "a".repeat(64), alert_type: "NODE_OFFLINE",
  severity: "CRITICAL", state: "FIRING", source: "node_agent", subject_type: "node",
  subject_ref: "node-1", summary: "GPU Node is offline", details: {},
  first_seen_at: "2026-08-27T08:00:00Z", last_seen_at: "2026-08-27T08:01:00Z",
  firing_at: "2026-08-27T08:01:00Z", occurrence_count: 2,
};
const resolvedAlert = { ...alert, id: "alert-2", fingerprint: "c".repeat(64), alert_type: "STORAGE_LOW", state: "RESOLVED", summary: "Storage headroom recovered", resolved_at: "2026-08-27T08:02:00Z" };
const evaluation = {
  id: "evaluation-1", policy_id: "policy-1", policy_key: "rag.embedding.production.success",
  policy_revision: 1, sli_key: "rag.embedding.success", environment: "PRODUCTION", objective: .99,
  observed_value: null, sample_count: 2, good_count: 2, bad_count: 0, state: "INSUFFICIENT_DATA",
  window_start: "2026-08-26T08:00:00Z", window_end: "2026-08-27T08:00:00Z",
  observed_at: "2026-08-27T08:00:00Z", allowed_bad: .02, consumed_bad: 0,
  remaining_bad: .02, evidence: { source: "gateway_requests" },
};
const capacity = {
  id: "capacity-1", observed_at: "2026-08-27T08:00:00Z", received_at: "2026-08-27T08:02:00Z",
  node_id: "node-1", node_name: "GPU Node", accelerator_id: "gpu-1", gpu_total_bytes: 17179869184,
  gpu_observed_bytes: 10737418240, gpu_external_bytes: 8589934592, gpu_managed_resident_bytes: 2147483648,
  gpu_leased_bytes: 0, gpu_reserve_bytes: 1073741824, gpu_schedulable_bytes: 5368709120,
  pressure_state: "NORMAL", system_ram_total_bytes: 68719476736, system_ram_available_bytes: 34359738368,
  storage_total_bytes: 2199023255552, storage_free_bytes: 1099511627776, availability: "STALE", freshness_seconds: 120,
};
const updatePreflight = {
  observed_at: "2026-09-23T08:00:00Z", status: "INCOMPLETE", read_only: true,
  current: { version: "1.3.0-rc.1", channel: "rc", schema_revision: "current-schema", agent_protocol_version: 1 },
  approved: {
    status: "UNKNOWN", version: null,
    notes: { status: "UNKNOWN", value: null, reason: "No approved update metadata is configured." },
    schema_revision: { status: "UNKNOWN", value: null, reason: "No approved update metadata is configured." },
  },
  impact: {
    schema: { status: "UNKNOWN", value: null, reason: "No approved update metadata is configured." },
    breaking: { status: "UNKNOWN", value: null, reason: "No approved update metadata is configured." },
  },
  backup: { required: { status: "UNKNOWN", value: null, reason: "No approved update metadata is configured." } },
  provenance: {
    current: { status: "UNKNOWN", source_commit: null, built_at: null, image_digest: null, reason: "Build provenance is unavailable." },
    approved: { status: "UNKNOWN", source_commit: null, built_at: null, image_digest: null, reason: "No approved update metadata is configured." },
  },
  execution: { available: false, control: "HUMAN_CONTROLLED" },
};

function mockOperations(failingRoutes: string[] = [], incidentRows?: unknown[]): void {
  const incidents = incidentRows ?? [{ id: "incident-1", fingerprint: "b".repeat(64), title: "Operational degradation on node node-1", state: "OPEN", severity: "CRITICAL", root_subject_type: "node", root_subject_ref: "node-1", correlation: "LIKELY_ROOT", first_seen_at: "2026-08-27T08:01:00Z", last_seen_at: "2026-08-27T08:01:00Z" }];
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (failingRoutes.some((route) => url.includes(route))) {
      return Promise.resolve(new Response(JSON.stringify({ detail: "read unavailable" }), { status: 503 }));
    }
    let payload: unknown = [];
    if (url.endsWith("/operator/identity")) payload = { subject: "admin:ops", role: "admin", authentication_method: "managed_operator_key", credential_id: "audit-admin", credential_expires_at: null, server_time: "2026-08-27T08:02:00Z", console_lock_after_seconds: 900 };
    else if (url.includes("/admin/audit/events")) payload = { events: [], next_cursor: null, limit: 50 };
    else if (url.endsWith("/artifact-jobs")) payload = [];
    else if (url.endsWith("/admin/operations/self-check")) payload = { observed_at: "2026-08-27T08:02:00Z", overall: "healthy", read_only: true, checks: ["nodes", "scheduler", "storage"].map((key) => ({ key, label: key, status: "pass", summary: `${key} evidence`, evidence: {}, next_action: { code: "none_required", summary: "Review evidence." } })) };
    else if (url.endsWith("/admin/recovery/dashboard")) payload = { observed_at: "2026-08-27T08:02:00Z", latest_verified_backup_id: "backup-1", latest_verified_backup_age_seconds: 7_200, stale_backup: false, backup_states: { VERIFIED: 1, FAILED: 0 }, verified_backup_count: 1 };
    else if (url.includes("/admin/operations/active-leases")) payload = {
      observed_at: "2026-08-27T08:02:00Z", completeness: "COMPLETE", limit: 100, returned_count: 1,
      leases: [{
        lease_id: "lease-1", project_id: "project-1", node_id: "node-1", accelerator_id: "gpu-1",
        deployment_id: "deployment-1", lease_state: "ACTIVE", workload_status: "RUNNING",
        priority: "production", lease_type: "request_execution", reserved_vram_bytes: 2_048,
        materialized_vram_bytes: 512, created_at: "2026-08-27T08:01:00Z",
        acquired_at: "2026-08-27T08:01:00Z", heartbeat_at: "2026-08-27T08:01:00Z",
        expires_at: "2026-08-27T08:03:00Z",
      }],
    };
    else if (url.endsWith("/admin/updates/preflight")) payload = updatePreflight;
    else if (url.endsWith("/overview")) payload = { status: "DEGRADED", observed_at: "2026-08-27T08:02:00Z", active_alerts: [alert], slo_evaluations: [evaluation], capacity: [capacity], capability_health: [{ capability: "rag.embedding", environment: "PRODUCTION", health: "healthy", node_id: "node-1" }], project_health: [{ project: "examplerag", capability: "rag.embedding", environment: "LAB", state: "ACTIVE" }], recent_failures: [], history_available: true };
    else if (url.includes("/slo-evaluations")) payload = [evaluation];
    else if (url.includes("/alerts")) payload = init?.method === "POST" && url.includes("acknowledge") ? { ...alert, state: "ACKNOWLEDGED" } : [alert, resolvedAlert];
    else if (url.includes("/capacity")) payload = [capacity];
    else if (url.includes("/incidents")) {
      const params = new URL(url, "http://localhost").searchParams;
      const offset = Number(params.get("offset") ?? 0);
      const limit = Number(params.get("limit") ?? incidents.length);
      payload = incidents.slice(offset, offset + limit);
    }
    return Promise.resolve(new Response(JSON.stringify(payload), { status: 200 }));
  }));
}

async function load(): Promise<void> {
  fireEvent.change(screen.getByLabelText("API-sleutel operator"), { target: { value: "operator-test" } });
  fireEvent.click(screen.getByRole("button", { name: "Operaties laden" }));
  await screen.findByText("Werkt beperkt");
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("M14 operations workspace", () => {
  it("shows admin update evidence as read-only and never offers update execution", async () => {
    mockOperations(); render(<OperationsWorkspace role="admin" />); await load();
    fireEvent.click(screen.getByRole("tab", { name: "Voorcontrole update" }));

    expect(await screen.findByRole("heading", { name: "Voorcontrole van de ModelForge-update" })).toBeInTheDocument();
    expect(screen.getByText("1.3.0-rc.1")).toBeInTheDocument();
    expect(within(screen.getByRole("article", { name: "Goedgekeurde release" })).getAllByText("Onbekend").length).toBeGreaterThan(0);
    expect(screen.getByText(/Elke update blijft onder menselijke controle/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /install|apply|deploy|installeer|toepassen|uitrollen/i })).not.toBeInTheDocument();
    const request = vi.mocked(fetch).mock.calls.find(([input]) => String(input).endsWith("/admin/updates/preflight"));
    expect(request).toBeDefined();
    expect((request?.[1] as RequestInit | undefined)?.method ?? "GET").toBe("GET");
  });

  it("hides the update preflight tab from operator sessions", async () => {
    mockOperations(); render(<OperationsWorkspace role="operator" />); await load();
    expect(screen.queryByRole("tab", { name: "Voorcontrole update" })).not.toBeInTheDocument();
  });

  it("shows a bounded read-only attention summary and avoids mutating inventory routes", async () => {
    mockOperations(); render(<OperationsWorkspace />); await load();

    expect(screen.getByRole("heading", { name: "Aandacht voor operaties" })).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Artifacttaken" })).toHaveTextContent("0 open · 0 mislukt");
    expect(screen.getByRole("article", { name: "Actieve leaserecords" })).toHaveTextContent("Bezig");
    expect(screen.getByRole("article", { name: "Actualiteit van back-ups" })).toHaveTextContent("Actueel");
    const requestedUrls = vi.mocked(fetch).mock.calls.map(([input]) => String(input));
    expect(requestedUrls.some((url) => url.includes("/api/v1/scheduler"))).toBe(false);
    expect(requestedUrls.some((url) => url.includes("/creative-resource/allocations"))).toBe(false);
  });

  it("shows current lease project, node and deployment identities without asserting GPU residency", async () => {
    mockOperations(); render(<OperationsWorkspace role="admin" />); await load();

    const leases = screen.getByRole("article", { name: "Actieve leaserecords" });
    expect(leases).toHaveTextContent("ACTIVE");
    expect(leases).toHaveTextContent("RUNNING");
    expect(leases).toHaveTextContent("project-1");
    expect(leases).toHaveTextContent("node-1");
    expect(leases).toHaveTextContent("deployment-1");
    expect(leases).not.toHaveTextContent(/resident model/i);
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/admin/operations/active-leases"))).toBe(true);
  });

  it("keeps the active lease inventory UNKNOWN when its API read fails", async () => {
    mockOperations(["/admin/operations/active-leases"]); render(<OperationsWorkspace role="admin" />); await load();

    const leases = screen.getByRole("article", { name: "Actieve leaserecords" });
    expect(leases).toHaveTextContent("Onbekend");
    expect(leases).toHaveTextContent("Lezen mislukt");
    expect(screen.queryByText("Operationele weergave niet beschikbaar")).not.toBeInTheDocument();
  });

  it("keeps a failed backup read unknown while other cockpit evidence loads", async () => {
    mockOperations(["/admin/recovery/dashboard"]); render(<OperationsWorkspace />); await load();

    expect(screen.getByRole("article", { name: "Actualiteit van back-ups" })).toHaveTextContent("Onbekend");
    expect(screen.getByRole("article", { name: "Actualiteit van back-ups" })).toHaveTextContent("Lezen mislukt");
    expect(screen.getByRole("article", { name: "Artifacttaken" })).toHaveTextContent("0 open · 0 mislukt");
    expect(screen.queryByText("Operationele weergave niet beschikbaar")).not.toBeInTheDocument();
  });

  it("adds an admin audit tab with the shared keyboard tab semantics", async () => {
    mockOperations(); render(<OperationsWorkspace />); await load();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Overzicht" }), { key: "End" });

    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/v1/admin/audit/events"))).toBe(true));
    expect(await screen.findByText("Geen auditgebeurtenissen komen overeen met deze filters.")).toBeInTheDocument();
    const auditTab = screen.getByRole("tab", { name: "Audit-tijdlijn" });
    expect(auditTab).toHaveAttribute("aria-selected", "true");
    expect(auditTab).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", auditTab.id);
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/v1/admin/audit/events"))).toBe(true);
  });

  it("separates current degradation from historical evidence confidence", async () => {
    mockOperations(); render(<OperationsWorkspace />); await load();
    expect(screen.getByText("Kritiek actief")).toBeInTheDocument();
    expect(screen.getByText("Historische samples beschikbaar")).toBeInTheDocument();
    expect(screen.getAllByText("rag.embedding")).toHaveLength(2);
    expect(screen.getByText(/"project": "examplerag"/)).toBeInTheDocument();
  });

  it("renders insufficient SLO data and production error budget without inventing health", async () => {
    mockOperations(); render(<OperationsWorkspace />); await load();
    fireEvent.click(screen.getByRole("tab", { name: "SLO's" }));
    expect(screen.getByText("INSUFFICIENT DATA")).toBeInTheDocument();
    expect(screen.getByText("2 (0 slecht)")).toBeInTheDocument();
    expect(screen.getByText("nog 0,02 over")).toBeInTheDocument();
  });

  it("shows alert lifecycle, stale capacity decomposition and incident causality", async () => {
    mockOperations(); render(<OperationsWorkspace />); await load();
    fireEvent.click(screen.getByRole("tab", { name: "Meldingen" }));
    expect(screen.getByText("GPU Node is offline")).toBeInTheDocument();
    expect(screen.getByText("Storage headroom recovered")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Bevestigen" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "GPU" }));
    expect(screen.getByText("Extern gebruik")).toBeInTheDocument();
    expect(screen.getByText("Plaatsbaar")).toBeInTheDocument();
    expect(screen.getByText("STALE")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Capaciteit" }));
    expect(screen.getByText(/ONVOLDOENDE GEGEVENS · minstens drie opgeslagen samples/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Incidenten" }));
    expect(screen.getByText("LIKELY_ROOT")).toBeInTheDocument();
  });

  it("loads incident history in bounded pages and stops after an empty-success page", async () => {
    const incidentRows = Array.from({ length: 200 }, (_, index) => ({
      id: `incident-${index + 1}`, fingerprint: String(index).padStart(64, "0"),
      title: `Operational incident ${index + 1}`, state: "OPEN", severity: "CRITICAL",
      root_subject_type: "node", root_subject_ref: `node-${index + 1}`, correlation: "LIKELY_ROOT",
      first_seen_at: "2026-08-27T08:01:00Z", last_seen_at: "2026-08-27T08:01:00Z",
    }));
    mockOperations([], incidentRows);
    render(<OperationsWorkspace />); await load();
    fireEvent.click(screen.getByRole("tab", { name: "Incidenten" }));

    expect(screen.getByRole("heading", { name: "Operational incident 1" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Operational incident 101" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Oudere incidenten laden" }));
    expect(await screen.findByRole("heading", { name: "Operational incident 101" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Operational incident 200" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Oudere incidenten laden" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Oudere incidenten laden" })).not.toBeInTheDocument());

    const incidentRequests = vi.mocked(fetch).mock.calls
      .map(([input]) => new URL(String(input), "http://localhost"))
      .filter((url) => url.pathname.endsWith("/admin/operations/incidents"));
    expect(incidentRequests.map((url) => [url.searchParams.get("limit"), url.searchParams.get("offset")])).toEqual([
      ["100", "0"], ["100", "100"], ["100", "200"],
    ]);
  });

  it("opens the exact alert selected by Quick Jump after loading the bounded index", async () => {
    mockOperations(); const view = render(<OperationsWorkspace targetAlertId="alert-1" />);
    fireEvent.change(screen.getByLabelText("API-sleutel operator"), { target: { value: "operator-test" } });
    fireEvent.click(screen.getByRole("button", { name: "Operaties laden" }));
    expect(await screen.findByText("GPU Node is offline")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Meldingen" })).toHaveAttribute("aria-selected", "true");
    expect(within(screen.getByRole("article", { name: "Melding alert-1" })).getByText("Snelsprongdoel")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Overzicht" }));
    view.rerender(<OperationsWorkspace targetAlertId="alert-2" />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Meldingen" })).toHaveAttribute("aria-selected", "true"));
    expect(within(screen.getByRole("article", { name: "Melding alert-2" })).getByText("Snelsprongdoel")).toBeInTheDocument();

    view.rerender(<OperationsWorkspace targetAlertId="missing-alert" />);
    expect(await screen.findByRole("status")).toHaveTextContent(/Melding missing-alert staat niet in de geladen/i);
    expect(screen.queryByText("Snelsprongdoel")).not.toBeInTheDocument();

    view.rerender(<OperationsWorkspace targetAlertId="alert-1" />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Meldingen" })).toHaveAttribute("aria-selected", "true"));
    expect(within(screen.getByRole("article", { name: "Melding alert-1" })).getByText("Snelsprongdoel")).toBeInTheDocument();
  });

  it("does not select a different alert when a Quick Jump target is absent", async () => {
    mockOperations(); render(<OperationsWorkspace targetAlertId="missing-alert" />);
    fireEvent.change(screen.getByLabelText("API-sleutel operator"), { target: { value: "operator-test" } });
    fireEvent.click(screen.getByRole("button", { name: "Operaties laden" }));
    expect(await screen.findByRole("status")).toHaveTextContent(/Melding missing-alert staat niet in de geladen/i);
    expect(screen.queryByText("Snelsprongdoel")).not.toBeInTheDocument();
  });

  it("keeps the existing tabs and supports keyboard selection of Audit Timeline and Troubleshooting", async () => {
    mockOperations(); render(<OperationsWorkspace />); await load();
    const overviewTab = screen.getByRole("tab", { name: "Overzicht" });
    const troubleshootingTab = screen.getByRole("tab", { name: "Probleemoplossing" });
    const auditTab = screen.getByRole("tab", { name: "Audit-tijdlijn" });
    fireEvent.keyDown(overviewTab, { key: "End" });

    expect(auditTab).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(auditTab).toHaveFocus());
    fireEvent.keyDown(auditTab, { key: "ArrowLeft" });
    expect(troubleshootingTab).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(troubleshootingTab).toHaveFocus());
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", troubleshootingTab.id);
    expect(screen.getByRole("tab", { name: "Zelftest" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Capaciteit" })).toBeInTheDocument();
  });
});
