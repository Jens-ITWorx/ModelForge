import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";

import { CommandPalette } from "./CommandPalette";
import { api, clearOperatorCredential, operatorCredentialReference, setOperatorCredential } from "../lib/api";
import { navigation } from "../navigation";
import type { ModelChangeCase, ProjectWorkspaceView } from "../model-management-types";
import type { BackupSet, CapabilityDeployment, MigrationPlan, ModelSummary, NodeState, OperationalAlert } from "../types";

const project = {
  id: "project-1", key: "atlas", name: "Atlas project", description: "Searchable workspace", active: true,
  owner: "Research", environment: "test", labels: [], source: "operator", production_eligible: false,
  state: "active", requirements: [], clients: [],
} satisfies ProjectWorkspaceView;

const model: ModelSummary = {
  id: "model-1", key: "local/needle-model", display_name: "Needle model", description: "Local test model",
  source_type: "local", upstream_provider: "local", upstream_source: "local/needle-model",
  upstream_metadata: {}, local_metadata: {}, interpretation_metadata: {}, modalities: [], parameter_metadata: {},
  license_metadata: {}, lifecycle: "active", revision_count: 1, artifact_count: 1,
  verification_status: "verified", deployment_status: "not_deployed", created_at: "2026-09-01T00:00:00Z",
  updated_at: "2026-09-01T00:00:00Z",
};

const change = {
  id: "change-1", project_binding_id: "binding-1", project_id: "project-1", project_key: "atlas",
  project_name: "Atlas project", capability: "text.generation", status: "searching", stored_status: "searching",
  status_reason: "Searching", version: 1, current: { display_name: "Current model" }, candidate: null,
  migration_plan_id: "migration-plan-1", impact: { migration_required: true, migration_kind: "REQUIRES_REINDEX" },
  next_action: "Review candidate",
} as ModelChangeCase;

const node = {
  id: "node-1", identity_key: "identity-1", identity_source: "persisted_uuid", hostname: "needle-host",
  display_name: "Research node", status: "active", os_name: "Linux", os_version: { value: "test", availability: "known" },
  architecture: "x86_64", kernel_version: { value: "6.6", availability: "known" },
  cpu_model: { value: "Test CPU", availability: "known" }, logical_cpu_count: { value: 16, availability: "known" },
  physical_core_count: { value: 8, availability: "known" }, total_ram_bytes: { value: 32, availability: "known" },
  available_ram_bytes: { value: 20, availability: "known" }, first_seen_at: "2026-09-01T00:00:00Z", enabled: true,
  liveness: "online", agent_health: "healthy", observation_source: "remote_agent", supported_capabilities: [],
  labels: { site: "lab" }, production_eligible: false, lab_eligible: true, benchmark_eligible: false,
  generation: 1, storage: [], accelerators: [],
} satisfies NodeState;

const deployment = {
  id: "deployment-1", capability: "text.generation@1", deployment_candidate_id: "candidate-1",
  artifact_set_id: "artifact-set-1", runtime_profile_id: "runtime-1", compute_node_id: "node-1", accelerator_id: "gpu-1",
  status: "READY", health_status: "HEALTHY", channel: "production", production: true,
} as CapabilityDeployment;

const backup = {
  id: "backup-set-1", backup_id: "needle-backup", state: "VERIFIED", policy_key: "daily", policy_revision: 1,
  modelforge_version: "1.3.0", environment_fingerprint: {}, database_identity: {}, destination_root: "backup-root",
  included_asset_classes: [], excluded_asset_classes: [], payload_bytes: 0, encrypted: false,
  verification_details: {}, legal_hold: false, restore_eligible: true, reason: "Scheduled backup",
  created_by: "operator", created_at: "2026-09-01T00:00:00Z", entries: [],
} satisfies BackupSet;

const alert = {
  id: "alert-1", rule_id: "rule-1", fingerprint: "fingerprint-1", alert_type: "node_unavailable",
  severity: "CRITICAL", state: "FIRING", source: "hardware", subject_type: "node", subject_ref: "node-1",
  summary: "Needle alert summary", details: {}, first_seen_at: "2026-09-01T00:00:00Z",
  last_seen_at: "2026-09-01T00:00:00Z", occurrence_count: 1,
} as OperationalAlert;

const migrationPlan = {
  id: "migration-plan-1", project_id: "project-1", project_binding_id: "binding-1",
  capability_contract_id: "contract-1", migration_class: "REQUIRES_REINDEX", environment: "LAB",
  state: "BACKFILLING", version: 2, generation: 1,
  adapter: { key: "examplerag.qdrant-reindex", version: "1", fingerprint: "a".repeat(64), operations: [] },
  source_identity: {}, target_identity: {}, source_data_target: "needle-source-v3",
  target_shadow_target: "needle-shadow-v4", source_space_ref: "space-v3", target_space_id: "space-v4",
  corpus_revision: "corpus-v3", migration_policy_revision: "policy-v3",
  validation_policy_revision_id: "validation-v3", lifecycle_approval_id: "approval-v3",
  rollback_target_ref: "needle-source-v3", total_expected_items: 25, completed_items: 4,
  failed_items: 0, retryable_items: 0, permanent_failed_items: 0, batch_size: 8,
  priority: "BACKGROUND", rollback_retention_days: 30, plan_fingerprint: "b".repeat(64),
  approval_fingerprint: "c".repeat(64), failure_details: {}, last_cursor: "4", cancel_requested: false,
  immutable_at: "2026-09-01T00:00:00Z", created_at: "2026-09-01T00:00:00Z",
  updated_at: "2026-09-01T00:00:00Z",
} as MigrationPlan;

function renderPalette(overrides: Partial<ComponentProps<typeof CommandPalette>> = {}) {
  const props: ComponentProps<typeof CommandPalette> = {
    open: true,
    navigation,
    models: [model],
    nodes: [node],
    deployments: [deployment],
    canSearchAdminEntities: false,
    onClose: vi.fn(),
    onNavigate: vi.fn(),
    ...overrides,
  };
  return render(<CommandPalette {...props} />);
}

beforeEach(() => {
  vi.spyOn(api, "projectWorkspace").mockResolvedValue([project]);
  vi.spyOn(api, "modelChanges").mockResolvedValue({ items: [change], total: 1 });
  vi.spyOn(api, "backupSets").mockResolvedValue([backup]);
  vi.spyOn(api, "operationalAlerts").mockResolvedValue([alert]);
  vi.spyOn(api, "migrationPlans").mockResolvedValue([migrationPlan]);
});

afterEach(() => {
  clearOperatorCredential();
  cleanup();
  vi.restoreAllMocks();
});

describe("Quick Jump entity search", () => {
  it("keeps project, model, and model-change search available", async () => {
    const onNavigate = vi.fn();
    renderPalette({ onNavigate });
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });

    fireEvent.change(input, { target: { value: "Atlas project" } });
    const projectResult = await screen.findAllByRole("option", { name: /Atlas project/ });
    fireEvent.click(projectResult[0]);
    expect(onNavigate).toHaveBeenLastCalledWith("projects", "#/projects/atlas");

    fireEvent.change(input, { target: { value: "Needle model" } });
    fireEvent.click(await screen.findByRole("option", { name: /Needle model/ }));
    expect(onNavigate).toHaveBeenLastCalledWith("models", "#/models/model-1");

    fireEvent.change(input, { target: { value: "Review candidate" } });
    fireEvent.click(await screen.findByRole("option", { name: /Atlas project ·/ }));
    expect(onNavigate).toHaveBeenLastCalledWith("projects", "#/changes/change-1");

    fireEvent.change(input, { target: { value: "migration-plan-1" } });
    expect(await screen.findByRole("option", { name: /Atlas project ·/ })).toBeInTheDocument();
  });

  it("searches loaded nodes and deployments and keeps keyboard selection", async () => {
    const onNavigate = vi.fn();
    const onClose = vi.fn();
    renderPalette({ onNavigate, onClose });
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });

    fireEvent.change(input, { target: { value: "needle-host" } });
    const nodeResult = await screen.findByRole("option", { name: /Research node/ });
    expect(nodeResult).toBeInTheDocument();
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "ArrowUp" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onNavigate).toHaveBeenCalledWith("nodes", "#/nodes/node-1");
    expect(onClose).toHaveBeenCalled();

    fireEvent.change(input, { target: { value: "text.generation@1" } });
    fireEvent.click(await screen.findByRole("option", { name: /text.generation@1/ }));
    expect(onNavigate).toHaveBeenLastCalledWith("capabilities", "#/advanced/capabilities?deployment=deployment-1");
  });

  it("accessibility-gate: announces when a search has no matching result", async () => {
    renderPalette();
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });
    fireEvent.change(input, { target: { value: "no-such-model-for-this-test" } });

    const emptyState = await screen.findByText(/Geen resultaat voor/);
    expect(emptyState).toHaveAttribute("role", "status");
    expect(emptyState).toHaveAttribute("aria-live", "polite");
  });

  it("searches bounded backup and alert indexes without losing other results when one index fails", async () => {
    setOperatorCredential("admin-secret");
    vi.mocked(api.operationalAlerts).mockRejectedValueOnce(new Error("alerts unavailable"));
    renderPalette({ canSearchAdminEntities: true });
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });

    fireEvent.change(input, { target: { value: "needle-backup" } });
    expect(await screen.findByRole("option", { name: /needle-backup/ })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/waarschuwingen.*niet beschikbaar/i);
    expect(api.backupSets).toHaveBeenCalledWith(operatorCredentialReference());
    expect(api.operationalAlerts).toHaveBeenCalledWith(operatorCredentialReference());

    fireEvent.change(input, { target: { value: "needle-host" } });
    expect(await screen.findByRole("option", { name: /Research node/ })).toBeInTheDocument();
  });

  it("searches operational alerts from the bounded admin index", async () => {
    setOperatorCredential("admin-secret");
    const onNavigate = vi.fn();
    renderPalette({ canSearchAdminEntities: true, onNavigate });
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });
    fireEvent.change(input, { target: { value: "Needle alert summary" } });

    expect(await screen.findByRole("option", { name: /node unavailable/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("option", { name: /node unavailable/ }));
    expect(onNavigate).toHaveBeenLastCalledWith("operations", "#/advanced/operations?alert=alert-1");
    expect(api.operationalAlerts).toHaveBeenCalledWith(operatorCredentialReference());
  });

  it("deep-links an exact backup set from the bounded search index", async () => {
    setOperatorCredential("admin-secret");
    const onNavigate = vi.fn();
    renderPalette({ canSearchAdminEntities: true, onNavigate });
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });
    fireEvent.change(input, { target: { value: "needle-backup" } });
    fireEvent.click(await screen.findByRole("option", { name: /needle-backup/ }));
    expect(onNavigate).toHaveBeenCalledWith("recovery", "#/advanced/recovery?backup=backup-set-1");
  });

  it("searches the bounded admin migration index and deep-links the exact plan", async () => {
    setOperatorCredential("admin-secret");
    const onNavigate = vi.fn();
    renderPalette({ canSearchAdminEntities: true, onNavigate });
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });
    fireEvent.change(input, { target: { value: "needle-shadow-v4" } });

    const result = await screen.findByRole("option", { name: /Migration plan · BACKFILLING.*REQUIRES_REINDEX/ });
    fireEvent.click(result);
    expect(onNavigate).toHaveBeenLastCalledWith("migrations", "#/advanced/migrations?migration=migration-plan-1");
    expect(api.migrationPlans).toHaveBeenCalledWith(operatorCredentialReference(), 100);
  });

  it("keeps a linked change result when only its action or localized migration alias matches", async () => {
    setOperatorCredential("admin-secret");
    const onNavigate = vi.fn();
    renderPalette({ canSearchAdminEntities: true, onNavigate });
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });
    fireEvent.change(input, { target: { value: "herindexering" } });

    fireEvent.click(await screen.findByRole("option", { name: /Atlas project/ }));
    expect(onNavigate).toHaveBeenLastCalledWith("projects", "#/changes/change-1");
  });

  it("does not request admin-only indexes for a viewer session", async () => {
    renderPalette({ canSearchAdminEntities: false });
    const input = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });
    fireEvent.change(input, { target: { value: "needle-host" } });

    expect(await screen.findByRole("option", { name: /Research node/ })).toBeInTheDocument();
    await waitFor(() => expect(api.projectWorkspace).toHaveBeenCalled());
    expect(api.backupSets).not.toHaveBeenCalled();
    expect(api.operationalAlerts).not.toHaveBeenCalled();
    expect(api.migrationPlans).not.toHaveBeenCalled();
  });
});
