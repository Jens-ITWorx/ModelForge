import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { SelfCheckReport, SelfCheckResult } from "../lib/api";
import type { ActiveSchedulerLease, ActiveSchedulerLeaseInventory, ArtifactJob, RecoveryDashboard } from "../types";
import { OperationsCockpit, type OperationsCockpitEvidence, type OperationsCockpitRead } from "./OperationsCockpit";

const unknown = <T,>(): OperationsCockpitRead<T> => ({ state: "unknown", reason: "not_loaded" });

afterEach(cleanup);

function job(id: string, status: string): ArtifactJob {
  return {
    id, plan_id: "plan-1", compute_node_id: "node-1", storage_root_id: "storage-1", status,
    attempt_count: 1, progress_bytes: 0, total_bytes: 100, current_file: null,
    cancel_requested: false, quarantine_relative_path: null, promoted_relative_path: null,
    error_code: status === "failed" ? "DOWNLOAD_FAILED" : null, error_message: null,
    result: {}, started_at: null, completed_at: null,
    created_at: "2026-09-23T08:00:00Z", updated_at: "2026-09-23T08:01:00Z",
  };
}

function selfCheckResult(key: SelfCheckResult["key"], status: SelfCheckResult["status"]): SelfCheckResult {
  return {
    key, label: key, status, summary: `${key} summary`, evidence: {},
    next_action: { code: "none_required", summary: "Review current evidence." },
  };
}

function selfCheck(statuses: Partial<Record<"nodes" | "scheduler" | "storage", SelfCheckResult["status"]>> = {}): SelfCheckReport {
  return {
    observed_at: "2026-09-23T08:05:00Z", overall: "healthy", read_only: true,
    checks: (["nodes", "scheduler", "storage"] as const).map((key) => selfCheckResult(key, statuses[key] ?? "pass")),
  };
}

function recovery(stale: boolean): RecoveryDashboard {
  return {
    observed_at: "2026-09-23T08:05:00Z", point_in_time_support: "SUPPORTED",
    latest_verified_backup_id: "backup-1", latest_verified_backup_at: "2026-09-23T06:00:00Z",
    latest_verified_backup_age_seconds: 7_200, latest_verified_schema_revision: "schema-1",
    backup_states: { VERIFIED: 1, FAILED: stale ? 1 : 0 }, verified_backup_count: 1,
    stale_backup: stale, backup_staleness_threshold_seconds: 86_400,
    last_restore_rehearsal_at: null, last_restore_rehearsal_state: null,
    observed_restore_seconds: null, observed_rpo_seconds: null, protected_asset_count: 1,
    unprotected_assets: [], readiness: [], coverage_ratio: 1,
    estimated_protected_bytes: 100, estimated_rehydratable_bytes: 100,
  };
}

function activeLease(): ActiveSchedulerLease {
  return {
    lease_id: "lease-1", project_id: "project-1", node_id: "node-1", accelerator_id: "gpu-1",
    deployment_id: "deployment-1", lease_state: "ACTIVE", workload_status: "RUNNING",
    priority: "PRODUCTION", lease_type: "REQUEST_EXECUTION", reserved_vram_bytes: 2_048,
    materialized_vram_bytes: 512, created_at: "2026-09-23T08:00:00Z",
    acquired_at: "2026-09-23T08:00:00Z", heartbeat_at: "2026-09-23T08:01:00Z",
    expires_at: "2026-09-23T08:02:00Z",
  };
}

function leaseInventory(leases: ActiveSchedulerLease[], completeness: ActiveSchedulerLeaseInventory["completeness"] = "COMPLETE"): ActiveSchedulerLeaseInventory {
  return {
    observed_at: "2026-09-23T08:05:00Z", completeness, limit: 100,
    returned_count: leases.length, leases,
  };
}

function evidence(): OperationsCockpitEvidence {
  return {
    jobs: { state: "loaded", value: [] },
    selfCheck: { state: "loaded", value: selfCheck() },
    recovery: { state: "loaded", value: recovery(false) },
    activeLeases: { state: "loaded", value: leaseInventory([]) },
  };
}

describe("OperationsCockpit", () => {
  it("keeps the overall state unknown when evidence has not loaded", () => {
    render(<OperationsCockpit evidence={{ jobs: unknown(), selfCheck: unknown(), recovery: unknown(), activeLeases: unknown() }} />);

    const overall = screen.getByRole("article", { name: "Algemene operationele status" });
    expect(within(overall).getByText(/Cockpit · Onbekend/)).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Artifacttaken" })).toHaveTextContent("Onbekend");
    expect(screen.getByRole("article", { name: "Actieve leaserecords" })).toHaveTextContent("Onbekend");
    expect(screen.getByRole("article", { name: "Actualiteit van back-ups" })).toHaveTextContent("Onbekend");
    expect(screen.getByRole("article", { name: "Gezondheid rekennodes" })).toHaveTextContent("Onbekend");
    expect(screen.getByRole("article", { name: "Gezondheid scheduler" })).toHaveTextContent("Onbekend");
    expect(screen.getByRole("article", { name: "Gezondheid opslag" })).toHaveTextContent("Onbekend");
  });

  it("groups current job, backup, scheduler lease, and self-check evidence", () => {
    const loaded = evidence();
    loaded.jobs = { state: "loaded", value: [job("job-open", "downloading"), job("job-failed", "failed"), job("job-done", "completed")] };
    loaded.selfCheck = { state: "loaded", value: selfCheck({ nodes: "pass", scheduler: "fail", storage: "warn" }) };
    loaded.recovery = { state: "loaded", value: recovery(true) };

    render(<OperationsCockpit evidence={loaded} />);

    expect(within(screen.getByRole("article", { name: "Algemene operationele status" })).getByText(/Cockpit · Aandacht nodig/)).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Artifacttaken" })).toHaveTextContent("1 open · 1 mislukt");
    expect(screen.getByRole("article", { name: "Actieve leaserecords" })).toHaveTextContent("In orde");
    expect(screen.getByRole("article", { name: "Actieve leaserecords" })).toHaveTextContent("geen actuele scheduler-leaserecords");
    expect(screen.getByRole("article", { name: "Actualiteit van back-ups" })).toHaveTextContent("Verouderd");
    expect(screen.getByRole("article", { name: "Gezondheid scheduler" })).toHaveTextContent("Mislukt");
    expect(screen.getByRole("article", { name: "Gezondheid opslag" })).toHaveTextContent("Waarschuwing");
  });

  it("does not infer a clean job inventory from the API's full 100-record page", () => {
    const loaded = evidence();
    loaded.jobs = { state: "loaded", value: Array.from({ length: 100 }, (_, index) => job(`job-${index}`, "completed")) };

    render(<OperationsCockpit evidence={loaded} />);

    expect(screen.getByRole("article", { name: "Artifacttaken" })).toHaveTextContent("nieuwste 100");
    expect(within(screen.getByRole("article", { name: "Algemene operationele status" })).getByText(/Cockpit · Onbekend/)).toBeInTheDocument();
    expect(screen.queryByText("NO KNOWN ISSUES")).not.toBeInTheDocument();
  });

  it("does not treat a non-read-only self-check report as current health evidence", () => {
    const loaded = evidence();
    loaded.selfCheck = { state: "loaded", value: { ...selfCheck({ nodes: "fail" }), read_only: false } };

    render(<OperationsCockpit evidence={loaded} />);

    expect(screen.getByRole("article", { name: "Gezondheid rekennodes" })).toHaveTextContent("Onbekend");
  });

  it("shows exact current project, node and deployment identities from a lease record", () => {
    const loaded = evidence();
    loaded.activeLeases = { state: "loaded", value: leaseInventory([activeLease()]) };

    render(<OperationsCockpit evidence={loaded} />);

    const card = screen.getByRole("article", { name: "Actieve leaserecords" });
    expect(card).toHaveTextContent("Bezig");
    expect(card).toHaveTextContent("project-1");
    expect(card).toHaveTextContent("node-1");
    expect(card).toHaveTextContent("deployment-1");
    expect(card).toHaveTextContent("RUNNING");
    expect(card).toHaveTextContent("Heartbeat");
    expect(card).toHaveTextContent("geen live controle van de rekennode");
    expect(card).not.toHaveTextContent(/resident model/i);
  });

  it("marks truncated lease lists UNKNOWN rather than treating them as complete", () => {
    const loaded = evidence();
    loaded.activeLeases = { state: "loaded", value: leaseInventory([activeLease()], "TRUNCATED") };

    render(<OperationsCockpit evidence={loaded} />);

    const card = screen.getByRole("article", { name: "Actieve leaserecords" });
    expect(card).toHaveTextContent("Onbekend");
    expect(card).toHaveTextContent("begrensde inventaris van 100 records is ingekort");
  });
});
