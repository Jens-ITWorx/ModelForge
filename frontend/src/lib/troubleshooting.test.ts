import { describe, expect, it } from "vitest";

import type {
  AcceleratorState, ArtifactJob, BackupSet, CapacitySnapshot, CapabilityDeployment, CompatibilityAssessment, GatewayRequest, OperationalAlert,
  HardwareState, MigrationCutoverOperation, MigrationPlan, NodeState, RecoveryDashboard,
  RuntimeProbe, SchedulerBudget, SecretSlotCatalog,
} from "../types";
import type { ProjectWorkspaceView } from "../model-management-types";
import { diagnoseTroubleshooting, type TroubleshootingEvidence } from "./troubleshooting";

const loaded = <T,>(value: T) => ({ state: "loaded" as const, value });
const unknown = <T,>(reason: "read_failed" | "admin_required" = "read_failed") => ({ state: "unknown" as const, reason }) as const;

const hardware = (nodeOverrides: Partial<NodeState> = {}): HardwareState => ({
  overview: { status: "active", inventory_state: "active", node_count: 1, accelerator_count: 1 },
  nodes: [{
    id: "node-1", identity_key: "gpu_node", identity_source: "agent", hostname: "gpu_node", display_name: "GPU Node",
    status: "active", os_version: { value: "Linux", availability: "known" }, kernel_version: { value: "6.1", availability: "known" },
    cpu_model: { value: "CPU", availability: "known" }, logical_cpu_count: { value: 8, availability: "known" }, physical_core_count: { value: 4, availability: "known" },
    total_ram_bytes: { value: 1024, availability: "known" }, available_ram_bytes: { value: 512, availability: "known" },
    first_seen_at: "2026-09-22T00:00:00Z", enabled: true, liveness: "online", agent_health: "healthy",
    observation_source: "remote_agent", supported_capabilities: [], labels: {}, production_eligible: false, lab_eligible: true,
    benchmark_eligible: false, generation: 1, storage: [], accelerators: [], ...nodeOverrides,
  }],
});

const baseEvidence = (): TroubleshootingEvidence => ({
  hardware: loaded(hardware()), capacity: loaded<CapacitySnapshot[]>([]), scheduler: loaded<SchedulerBudget[]>([]),
  artifactJobs: loaded<ArtifactJob[]>([]), operationalAlerts: loaded<OperationalAlert[]>([]),
  assessments: loaded<CompatibilityAssessment[]>([]), probes: loaded<RuntimeProbe[]>([]),
  deployments: loaded<CapabilityDeployment[]>([]), projects: loaded<ProjectWorkspaceView[]>([]), secretSlots: loaded<SecretSlotCatalog>({
    slot: { slot: "huggingface_control_plane", revision: 1, source: "deployment", state: "deployment", configured: true,
      consumer: "huggingface_control_plane_metadata", application_mode: "new_requests", root_key_available: false,
      candidate_version: null, active_version: null, node_credentials_managed: false, versions: [] }, deployment_secrets: [],
  }),
  gatewayRequests: loaded<GatewayRequest[]>([]), backups: loaded<BackupSet[]>([]), recovery: loaded<RecoveryDashboard>({
    observed_at: "2026-09-22T00:00:00Z", point_in_time_support: "NOT_SUPPORTED", backup_states: {}, verified_backup_count: 1,
    stale_backup: false, backup_staleness_threshold_seconds: 86400, protected_asset_count: 1, unprotected_assets: [],
    readiness: [], coverage_ratio: 1, estimated_protected_bytes: 1, estimated_rehydratable_bytes: 0,
  }), migrations: loaded<MigrationPlan[]>([]), cutovers: loaded<MigrationCutoverOperation[]>([]),
});

describe("typed Operations troubleshooting", () => {
  it("keeps every check unknown when its evidence source did not load", () => {
    const evidence = baseEvidence();
    evidence.hardware = unknown();
    evidence.capacity = unknown();
    evidence.scheduler = unknown();
    evidence.artifactJobs = unknown();
    evidence.operationalAlerts = unknown("admin_required");
    evidence.assessments = unknown();
    evidence.probes = unknown();
    evidence.deployments = unknown();
    evidence.projects = unknown();
    evidence.secretSlots = unknown();
    evidence.gatewayRequests = unknown("admin_required");
    evidence.backups = unknown("admin_required");
    evidence.recovery = unknown("admin_required");
    evidence.migrations = unknown("admin_required");
    evidence.cutovers = unknown("admin_required");

    expect(diagnoseTroubleshooting(evidence).every((check) => check.state === "UNKNOWN")).toBe(true);
  });

  it("maps typed node, GPU, capacity, artifact and runtime failures to their observed IDs", () => {
    const evidence = baseEvidence();
    const gpu = {
      id: "gpu-1", node_id: "node-1", status: "degraded", status_reason: "inventory degraded", device_index: 0,
      device_uuid: "GPU-1", pci_bus_id: { value: "0000:01:00.0", availability: "known" }, name: "GPU", vendor: "NVIDIA",
      architecture: { value: "Ada", availability: "known" }, compute_capability_major: { value: 8, availability: "known" },
      compute_capability_minor: { value: 9, availability: "known" }, total_vram_bytes: { value: 1024, availability: "known" },
      driver_version: { value: "1", availability: "known" }, cuda_driver_version: { value: "1", availability: "known" },
      mig_mode_current: { value: false, availability: "known" }, first_seen_at: "2026-09-22T00:00:00Z",
      telemetry: { observed_at: "2026-09-22T00:00:00Z", used_vram_bytes: { value: null, availability: "temporarily_failed" } },
    } as unknown as AcceleratorState;
    evidence.hardware = loaded(hardware({ liveness: "offline", accelerators: [gpu] }));
    evidence.capacity = loaded([{ id: "capacity-1", observed_at: "2026-09-22T00:00:00Z", received_at: "2026-09-22T00:00:00Z",
      node_id: "node-1", node_name: "GPU Node", accelerator_id: "gpu-1", pressure_state: "CRITICAL", availability: "STALE", freshness_seconds: 120 } as CapacitySnapshot]);
    evidence.artifactJobs = loaded([{ id: "artifact-job-1", plan_id: "plan-1", compute_node_id: "node-1", storage_root_id: "root-1",
      status: "failed", attempt_count: 1, progress_bytes: 0, total_bytes: 12, cancel_requested: false,
      error_code: "verification_digest_mismatch", result: {}, created_at: "2026-09-22T00:00:00Z", updated_at: "2026-09-22T00:00:00Z" }]);
    evidence.probes = loaded([{ id: "probe-1", artifact_set_id: "set-1", runtime_profile_id: "profile-1", compute_node_id: "node-1",
      compatibility_assessment_id: "assessment-1", execution_approval_id: "approval-1", status: "failed", attempt_count: 1,
      cancel_requested: false, load_result: {}, health_result: {}, inference_result: {}, unload_result: {}, measured_resources: {},
      runtime_facts: {}, environment_fingerprint: "fingerprint", failure_code: "GPU_OOM", created_at: "2026-09-22T00:00:00Z",
      updated_at: "2026-09-22T00:00:00Z" }]);

    const checks = Object.fromEntries(diagnoseTroubleshooting(evidence).map((check) => [check.id, check]));
    expect(checks.nodes.state).toBe("ISSUE_OBSERVED");
    expect(checks.nodes.evidence.join(" ")).toContain("node-1");
    expect(checks.gpu.state).toBe("ISSUE_OBSERVED");
    expect(checks.gpu.evidence.join(" ")).toContain("temporarily_failed");
    expect(checks.capacity.state).toBe("ISSUE_OBSERVED");
    expect(checks.capacity.evidence.join(" ")).toContain("capacity-1");
    expect(checks.artifacts.state).toBe("ISSUE_OBSERVED");
    expect(checks.artifacts.evidence.join(" ")).toContain("verification_digest_mismatch");
    expect(checks.runtime.state).toBe("ISSUE_OBSERVED");
    expect(checks.runtime.evidence.join(" ")).toContain("GPU_OOM");
  });

  it("does not infer an NVML failure by parsing a generic node error string", () => {
    const evidence = baseEvidence();
    evidence.hardware = loaded(hardware({ last_connection_error: "NVIDIA_NVML_UNAVAILABLE from an untyped agent message" }));

    const gpu = diagnoseTroubleshooting(evidence).find((check) => check.id === "gpu");
    expect(gpu?.state).toBe("UNKNOWN");
    expect(gpu?.evidence.join(" ")).not.toContain("NVIDIA_NVML_UNAVAILABLE");
  });

  it("maps only active typed artifact integrity alerts to findings", () => {
    const evidence = baseEvidence();
    evidence.operationalAlerts = loaded([{
      id: "alert-1", rule_id: "rule-1", fingerprint: "fingerprint", alert_type: "ARTIFACT_INTEGRITY",
      severity: "CRITICAL", state: "FIRING", source: "artifact_service", subject_type: "artifact_job",
      subject_ref: "job-1", summary: "Digest verification failed", details: {}, first_seen_at: "2026-09-22T00:00:00Z",
      last_seen_at: "2026-09-22T00:00:00Z", occurrence_count: 1,
    }]);

    const artifacts = diagnoseTroubleshooting(evidence).find((check) => check.id === "artifacts");
    expect(artifacts?.state).toBe("ISSUE_OBSERVED");
    expect(artifacts?.evidence.join(" ")).toContain("alert-1");
  });

  it("uses project credential readiness and typed backup and migration failures", () => {
    const evidence = baseEvidence();
    evidence.projects = loaded([{ id: "project-1", key: "demo", name: "Demo", description: "", active: true, owner: null,
      environment: "lab", labels: [], source: "operator", production_eligible: null, state: "needs_attention", clients: [],
      requirements: [{ id: "binding-1", capability: "rag.embedding@1", channel: "stable", priority: "interactive",
        migration_support: "reindex", deprecated: false, deployment_id: null, deployment_health: "unavailable", credential_ready: false,
        connectivity_checked_at: null, capability_checked_at: null, capability_check_request_id: null, state: "needs_attention", blockers: [] }] }]);
    evidence.gatewayRequests = loaded([{ request_id: "request-1", capability: "rag.embedding@1", status: "failed",
      failure_code: "CAPABILITY_NOT_AUTHORIZED", created_at: "2026-09-22T00:00:00Z" }]);
    const recovery = baseEvidence().recovery;
    if (recovery.state !== "loaded") throw new Error("test recovery evidence should be loaded");
    evidence.recovery = loaded({ ...recovery.value, latest_verified_backup_id: null, stale_backup: true });
    evidence.backups = loaded([{ id: "backup-1", backup_id: "backup-1", state: "FAILED", policy_key: "daily", policy_revision: 1,
      modelforge_version: "1", environment_fingerprint: {}, database_identity: {}, destination_root: "/backup", included_asset_classes: [],
      excluded_asset_classes: [], payload_bytes: 0, encrypted: true, verification_details: {}, failure_code: "MANIFEST_INCOMPLETE",
      legal_hold: false, restore_eligible: false, reason: "failed", created_by: "test", created_at: "2026-09-22T00:00:00Z", entries: [] }]);
    evidence.migrations = loaded([{ id: "migration-1", project_id: "project-1", project_binding_id: "binding-1", capability_contract_id: "contract-1",
      migration_class: "REQUIRES_REINDEX", environment: "LAB", state: "FAILED", version: 1, generation: 1,
      adapter: { key: "vector", version: "1", fingerprint: "f", operations: [] }, source_identity: {}, target_identity: {},
      source_data_target: "source", target_shadow_target: "target", source_space_ref: "space-1", target_space_id: "space-2",
      corpus_revision: "r1", migration_policy_revision: "r1", validation_policy_revision_id: "policy-1", lifecycle_approval_id: "approval-1",
      rollback_target_ref: "source", total_expected_items: 1, completed_items: 0, failed_items: 1, retryable_items: 0,
      permanent_failed_items: 1, batch_size: 1, priority: "BACKGROUND", rollback_retention_days: 1, plan_fingerprint: "f",
      approval_fingerprint: "a", failure_code: "VALIDATION_FAILED", failure_details: {}, cancel_requested: false, immutable_at: "2026-09-22T00:00:00Z",
      created_at: "2026-09-22T00:00:00Z", updated_at: "2026-09-22T00:00:00Z" }]);

    const checks = Object.fromEntries(diagnoseTroubleshooting(evidence).map((check) => [check.id, check]));
    expect(checks.credentials.state).toBe("ISSUE_OBSERVED");
    expect(checks.credentials.evidence.join(" ")).toContain("binding-1");
    expect(checks.credentials.evidence.join(" ")).toContain("CAPABILITY_NOT_AUTHORIZED");
    expect(checks.backups.state).toBe("ISSUE_OBSERVED");
    expect(checks.backups.evidence.join(" ")).toContain("MANIFEST_INCOMPLETE");
    expect(checks.migrations.state).toBe("ISSUE_OBSERVED");
    expect(checks.migrations.evidence.join(" ")).toContain("VALIDATION_FAILED");
  });
});
