import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LifecycleWorkspace } from "./LifecycleWorkspace";

function mockLifecycle(latency: number | null = 92, status = "RUNNING"): void {
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
    const url = String(input); let payload: unknown = [];
    if (url.includes("approval-policies")) payload = [{ id: "policy-1", key: "project-production", revision: 1, scope: "PROJECT_PRODUCTION", requirements: { production_validation: "SATISFIED" }, fingerprint: "a".repeat(64), active: true, created_by: "system", created_at: "2026-08-26T10:00:00Z" }];
    if (url.includes("approval-requests")) payload = [{ id: "approval-1", policy_revision_id: "policy-1", policy_key: "project-production", policy_revision: 1, version: 1, target_type: "PROJECT_BINDING", target_ref: "examplevision-vision", environment: "PRODUCTION", requested_transition: "STABLE", evidence_snapshot: { declared: { artifact_set_id: "artifact-1", model_revision_id: "revision-1", security: "APPROVED", license: "APPROVED", runtime_probe_id: "probe-1", evaluation: "EVALUATED", engineering_integration: "PASS", platform_readiness: "PROMOTION_ELIGIBLE", project_fit: "REQUIRES_MORE_EVIDENCE", scheduler_readiness: "READY", rollback_target_ref: "vision-lab-stable", production_validation: "DEFERRED_EXTERNAL_VALIDATION" }, resolved: {} }, evidence_fingerprint: "b".repeat(64), status: "BLOCKED", blockers: ["REQUIRED_EXTERNAL_VALIDATION_NOT_SATISFIED"], warnings: [], requested_by: "operator", reason: "M12 blocker rehearsal", created_at: "2026-08-26T10:01:00Z" }];
    if (url.includes("subjects")) payload = [{ id: "subject-1", target_type: "LAB_REHEARSAL", target_ref: "vision-safe-lab", environment: "LAB", state: "LAB_READY", version: 1, created_at: "2026-08-26T10:00:00Z", updated_at: "2026-08-26T10:00:00Z" }];
    if (url.includes("promotion-plans")) payload = [{ id: "plan-1", approval_request_id: "approval-2", subject_id: "subject-1", current_state: "LAB_READY", desired_state: "LAB_STABLE", migration_class: "behavioral", rollback_target_ref: "vision-lab-previous", project_consumers: [], affected_identities: {}, impact_analysis: { projects: [], runtime_deployments: ["deployment-1"] }, canary_strategy: { mode: "REQUEST" }, drain_strategy: {}, health_gates: {}, automatic_abort_conditions: ["HEALTH_FAILURE"], plan_fingerprint: "c".repeat(64), status: "APPROVED", version: 2, created_by: "requester", approved_by: "approver", immutable_at: "2026-08-26T10:02:00Z", created_at: "2026-08-26T10:01:00Z" }];
    if (url.includes("operations")) payload = [{ id: "operation-1", promotion_plan_id: "plan-1", version: 2, stage: "VERIFYING", idempotency_key: "m12-test", expected_subject_version: 1, requester: "requester", approver: "approver", executor: "executor", failure_details: {}, started_at: "2026-08-26T10:03:00Z", canary: { id: "canary-1", mode: "REQUEST", traffic_percent: 0, target_request_count: 3, request_count: 2, error_count: 0, latency_p95_ms: latency, status, thresholds: { max_error_rate: 0, max_latency_p95_ms: 1000 } } }];
    if (url.includes("retention-policies")) payload = [{ id: "retention-1", key: "standard-rollback", revision: 1, minimum_rollback_days: 30, requirements: { previous_stable: "rollback_window" }, fingerprint: "d".repeat(64), active: true, created_by: "system", created_at: "2026-08-26T10:00:00Z" }];
    if (url.includes("cleanup-plans")) payload = [{ id: "cleanup-1", target_type: "ARTIFACT_SET", target_ref: "artifact-1", action: "ARCHIVE_METADATA", dependencies: [{ type: "CAPABILITY_DEPLOYMENT", ref: "deployment-1", blocking: true }], dependency_digest: "e".repeat(64), reclaimable_bytes: 1_500_000_000, retention_state: "ROLLBACK_RETAINED", blockers: ["CAPABILITY_DEPLOYMENT:deployment-1"], status: "BLOCKED", created_by: "operator", created_at: "2026-08-26T10:04:00Z" }];
    if (url.includes("events")) payload = [{ id: "event-1", event_type: "APPROVAL_REQUESTED", object_type: "PROJECT_BINDING", object_ref: "examplevision-vision", actor: "operator", actor_role: "REQUESTER", evidence_ids: [], reason: "M12 blocker rehearsal", change_id: "approval-1", details: {}, occurred_at: "2026-08-26T10:01:00Z" }];
    return Promise.resolve(new Response(JSON.stringify(payload), { status: 200 }));
  }));
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("M12 lifecycle operator workspace", () => {
  it("shows exact deferred-validation evidence and a human blocker", async () => {
    mockLifecycle(); render(<LifecycleWorkspace />);
    fireEvent.change(screen.getByLabelText("API-sleutel operator"), { target: { value: "operator-test" } });
    fireEvent.click(screen.getByRole("button", { name: "Levenscyclus laden" }));
    expect(await screen.findByText("examplevision-vision")).toBeInTheDocument();
    expect(screen.getByText("REQUIRED_EXTERNAL_VALIDATION_NOT_SATISFIED")).toBeInTheDocument();
    expect(screen.getByText(/externe validatie in productie is uitgesteld/i)).toBeInTheDocument();
    expect(screen.getByText("DEFERRED_EXTERNAL_VALIDATION")).toBeInTheDocument();
  });

  it("renders canary thresholds, rollback controls, retention and dependency blockers", async () => {
    mockLifecycle(); render(<LifecycleWorkspace />);
    fireEvent.change(screen.getByLabelText("API-sleutel operator"), { target: { value: "operator-test" } });
    fireEvent.click(screen.getByRole("button", { name: "Levenscyclus laden" }));
    await screen.findByText("examplevision-vision");
    fireEvent.click(screen.getByRole("tab", { name: "Canaries" }));
    expect(screen.getByText("2 / 3")).toBeInTheDocument(); expect(screen.getByText("92 ms")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Rollbacks" }));
    expect(screen.getByRole("button", { name: "Rollback nakijken" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Bewaring" }));
    expect(screen.getByText("30 dagen")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Opruiming" }));
    expect(screen.getByText("Kan niet verwijderen: CAPABILITY_DEPLOYMENT")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Expliciete uitvoering nakijken" })).not.toBeInTheDocument();
  });
  it.each(["RUNNING", "READY_FOR_PROMOTION_REVIEW"])("keeps %s observations read-only and explains pending evidence", async (status) => {
    mockLifecycle(null, status); render(<LifecycleWorkspace />);
    fireEvent.change(screen.getByLabelText("API-sleutel operator"), { target: { value: "operator-test" } });
    fireEvent.click(screen.getByRole("button", { name: "Levenscyclus laden" }));
    await screen.findByText("examplevision-vision");
    fireEvent.click(screen.getByRole("tab", { name: "Canaries" }));
    expect(screen.getByText("onbekend")).toBeInTheDocument();
    expect(screen.queryByText("0 ms")).not.toBeInTheDocument();
    expect(screen.getByText(/handmatige waarnemingen of waarnemingen uit een oefenrun komen niet in aanmerking voor promotie naar productie/i)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Het verzamelen van gezaghebbend gateway-bewijs is nog bezig");
    expect(screen.queryByRole("button", { name: "Record healthy request" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Inject LAB health failure" })).not.toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).endsWith("/canary"))).toBe(false);
  });

});
