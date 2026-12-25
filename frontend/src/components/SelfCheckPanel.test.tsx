import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SelfCheckPanel } from "./SelfCheckPanel";
import type { SelfCheckActionCode, SelfCheckKey, SelfCheckReport, SelfCheckResult, SelfCheckStatus } from "../lib/api";

const check = (key: SelfCheckKey, label: string, status: SelfCheckStatus, summary: string, actionCode: SelfCheckActionCode, actionSummary: string, evidence: Record<string, unknown> = {}, detail: string | null = null): SelfCheckResult => ({
  key, label, status, summary, detail, evidence, next_action: { code: actionCode, summary: actionSummary },
});

const report: SelfCheckReport = {
  observed_at: "2026-09-06T00:00:00Z",
  overall: "degraded",
  read_only: true,
  checks: [
    check("api", "API identity", "pass", "API service identity is available", "none_required", "No operator follow-up is indicated by this check.", { service_name: "ModelForge", version: "1.3.0" }),
    check("database", "PostgreSQL and schema", "pass", "Schema is compatible", "none_required", "No operator follow-up is indicated by this check.", { schema_revision: "20260830_0024" }),
    check("redis", "Redis", "fail", "Redis did not answer", "check_redis", "Review Redis availability and its configured connection.", {}, "ConnectionError"),
    check("manifests", "Authoritative manifests", "warn", "A manifest requires review", "review_manifests", "Review the authoritative manifest files and their deployment mount."),
    check("storage", "Storage roots", "unknown", "Capacity evidence unavailable", "review_storage", "Review storage root availability and capacity evidence."),
    check("nodes", "Compute node freshness", "warn", "One node is stale", "review_node_freshness", "Review node heartbeat freshness and enrollment state.", { stale_nodes: ["GPU Node"] }),
    check("scheduler", "Scheduler inputs", "unknown", "Scheduler inputs are incomplete", "review_scheduler_inputs", "Review scheduler policy and registered accelerator inputs."),
    check("deployments", "Stable deployments", "pass", "Production deployment records are available", "none_required", "No operator follow-up is indicated by this check."),
    check("backup", "Verified backup freshness", "unknown", "Backup freshness unavailable", "verify_backup_payload", "Review the latest verified backup and its retained payload."),
    check("credentials", "Operator credential metadata", "warn", "Credential metadata needs review", "review_credentials", "Review credential source and expiry metadata without exposing secrets."),
    check("configuration", "Production configuration", "fail", "Required configuration is missing", "complete_configuration", "Complete documented production-required settings."),
    check("release", "Release identity", "pass", "Release identity is available", "none_required", "No operator follow-up is indicated by this check."),
  ],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Self Check panel", () => {
  it("runs on explicit action and renders all checks, actions, limits, and safe evidence", async () => {
    const request = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => Promise.resolve(
      new Response(JSON.stringify(report), { status: 200 }),
    ));
    vi.stubGlobal("fetch", request);
    const token = "operator-secret-test-value";
    render(<SelfCheckPanel token={token} />);

    expect(request).not.toHaveBeenCalled();
    expect(screen.getByText(/nog niet uitgevoerd/i)).toBeInTheDocument();
    const runButton = screen.getByRole("button", { name: "Zelftest uitvoeren" });
    runButton.focus();
    fireEvent.click(runButton);

    expect(await screen.findByText("DEGRADED")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Opnieuw uitvoeren" })).toHaveFocus();
    expect(screen.getByText(/TOTAAL · Alleen lezen/i)).toBeInTheDocument();
    const summary = screen.getByRole("region", { name: "Samenvatting zelftest" });
    expect(within(summary).getByText("4")).toBeInTheDocument();
    expect(within(summary).getByText("3")).toBeInTheDocument();
    expect(screen.getByText("PostgreSQL and schema")).toBeInTheDocument();
    expect(screen.getByText("Compute node freshness")).toBeInTheDocument();
    expect(screen.getByText("ConnectionError")).toBeInTheDocument();
    for (const label of ["API identity", "Redis", "Authoritative manifests", "Storage roots", "Scheduler inputs", "Stable deployments", "Verified backup freshness", "Operator credential metadata", "Production configuration", "Release identity"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.getAllByText("Volgende actie")).toHaveLength(report.checks.length);
    const backupCheck = screen.getByText("Backup freshness unavailable").closest("article");
    expect(backupCheck).not.toBeNull();
    expect(within(backupCheck!).getByText("Onbekend")).toBeInTheDocument();
    expect(within(backupCheck!).getByText("VERIFY BACKUP PAYLOAD")).toBeInTheDocument();
    expect(within(backupCheck!).getByText(/latest verified backup and its retained payload/i)).toBeInTheDocument();
    expect(screen.getByText(/Er wordt geen herstelactie of schrijfprobe uitgevoerd/i)).toBeInTheDocument();
    expect(screen.getByText(/De actualiteit van rekennodes weerspiegelt opgeslagen heartbeatgegevens/i)).toBeInTheDocument();
    expect(screen.getByText(/schedulercontrole beoordeelt beleid en acceleratorinvoer; ze test de feitelijke plaatsing niet/i)).toBeInTheDocument();
    expect(screen.getByText(/De back-upstatus gebruikt metadata; payloadhashes worden niet opnieuw gecontroleerd/i)).toBeInTheDocument();
    expect(screen.getByText(/Opslagroots worden niet met een schrijfprobe getest/i)).toBeInTheDocument();
    expect(screen.getByText(/Controles van toegangsgegevens bekijken metadata en kunnen de geldigheid van een token niet vaststellen/i)).toBeInTheDocument();
    expect(screen.getByText(/Onbekend is niet In orde/i)).toBeInTheDocument();
    fireEvent.click(screen.getAllByText("Bewijs")[0]);
    expect(screen.getByText(/20260830_0024/)).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(token);
    expect(request).toHaveBeenCalledTimes(1);
    const [url, init] = request.mock.calls[0];
    expect(String(url)).toContain("/api/v1/admin/operations/self-check");
    const headers = new Headers(init?.headers);
    expect(headers.get("X-ModelForge-Admin-Token")).toBe(token);
  });

  it("announces loading and keeps the focused retry action available after completion", async () => {
    let resolveRequest: ((response: Response) => void) | undefined;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { resolveRequest = resolve; })));
    render(<SelfCheckPanel token="operator-test" />);

    const button = screen.getByRole("button", { name: "Zelftest uitvoeren" });
    button.focus();
    fireEvent.click(button);

    expect(screen.getByRole("status")).toHaveTextContent(/Begrensde diagnose \(alleen lezen\) verzamelen/i);
    expect(button).toBeDisabled();
    await act(async () => { resolveRequest?.(new Response(JSON.stringify(report), { status: 200 })); });
    expect(await screen.findByText("DEGRADED")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Opnieuw uitvoeren" })).toHaveFocus();
  });

  it("does not run without an operator credential", () => {
    const request = vi.fn();
    vi.stubGlobal("fetch", request);
    render(<SelfCheckPanel token="" />);

    expect(screen.getByRole("button", { name: "Zelftest uitvoeren" })).toBeDisabled();
    expect(request).not.toHaveBeenCalled();
  });

  it("keeps failures explicit and allows retry without inventing healthy state", async () => {
    let attempts = 0;
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => Promise.resolve(
      attempts++ === 0
        ? new Response(JSON.stringify({ error: { code: "dependency_failure", message: "DB unavailable", correlation_id: "corr-1", details: {} } }), { status: 503 })
        : new Response(JSON.stringify(report), { status: 200 }),
    )));
    render(<SelfCheckPanel token="operator-test" />);

    fireEvent.click(screen.getByRole("button", { name: "Zelftest uitvoeren" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("DB unavailable"));
    expect(screen.queryByText("HEALTHY")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Zelftest uitvoeren" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Zelftest uitvoeren" }));
    expect(await screen.findByText("DEGRADED")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
