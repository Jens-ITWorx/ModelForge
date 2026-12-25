export type Availability = "known" | "unknown" | "unsupported" | "unavailable" | "temporarily_failed";
export interface UpdateEvidence { status: "KNOWN" | "UNKNOWN"; value: string | boolean | null; reason: string | null; }
export interface UpdatePreflightReport {
  observed_at: string; status: "INCOMPLETE"; read_only: true;
  current: { version: string; channel: string; schema_revision: string; agent_protocol_version: number };
  approved: { status: "UNKNOWN"; version: string | null; notes: UpdateEvidence; schema_revision: UpdateEvidence };
  impact: { schema: UpdateEvidence; breaking: UpdateEvidence };
  backup: { required: UpdateEvidence };
  provenance: Record<"current" | "approved", {
    status: "AVAILABLE" | "UNKNOWN"; source_commit: string | null; built_at: string | null;
    image_digest: string | null; reason: string | null;
  }>;
  execution: { available: false; control: "HUMAN_CONTROLLED" };
}
export interface ModelUpdateWatch {
  id: string; model_id: string; upstream_ref: string; baseline_revision_id: string;
  baseline_commit_sha: string; last_checked_at: string | null; last_error_code: string | null;
  enabled: boolean; version: number;
}
export interface ModelUpdateMonitor { enabled: boolean; check_interval_seconds: number; }
export interface ModelUpdateNotice {
  id: string; watch_id: string; model_id: string; baseline_commit_sha: string;
  candidate_revision_id: string; candidate_commit_sha: string;
  status: "new" | "dismissed"; discovered_at: string;
}
export type CreativeAllocationState = "queued" | "granted" | "blocked" | "uncertain" | "released";
export type CreativeWorkload =
  | "image"
  | "video"
  | "chat"
  | "speech_generation"
  | "voice_clone"
  | "music_generation"
  | "sound_generation"
  | "foley_generation"
  | "transcription"
  | "audio_enhancement"
  | "lip_sync"
  | "lora_training";
export interface CreativeResourceAllocation {
  allocation_id: string;
  project_id: string;
  installation_id: string;
  request_id: string;
  workload: CreativeWorkload;
  resource_ref: string;
  provider_resource_id: string;
  required_vram_bytes: number;
  priority: "production" | "interactive" | "background" | "benchmark";
  state: CreativeAllocationState;
  decision_code: string;
  required_actions: Array<"release_idle_comfy" | "unload_configured_ollama">;
  accelerator_id: string | null;
  acquired_at: string;
  heartbeat_at: string | null;
  expires_at: string | null;
  uncertain_at: string | null;
  released_at: string | null;
}
export interface CreativeResourceAllocationPage {
  items: CreativeResourceAllocation[];
  total: number;
}
export interface CreativeResourceBinding {
  resource_id: string;
  project_id: string;
  resource_ref: string;
  workload: CreativeWorkload;
  provider_resource_id: string;
  approved: boolean;
  configured_vram_bytes: number;
  measured_peak_vram_bytes: number | null;
  measurement_count: number;
  updated_at: string;
}
export interface CreativeResourceBindingPage {
  items: CreativeResourceBinding[];
  total: number;
}
export interface CreativeResourceReconcile {
  action: "confirm_released" | "keep_uncertain";
  reason: string;
}
export type HardwareStatus = "unknown" | "active" | "missing" | "unavailable" | "degraded" | "pending" | "decommissioned";
export type NodeLiveness = "online" | "stale" | "offline" | "disabled" | "decommissioned";
export interface ObservedValue<T> { value: T | null; availability: Availability; reason?: string | null; }

export interface AcceleratorTelemetry {
  observed_at: string;
  used_vram_bytes: ObservedValue<number>; free_vram_bytes: ObservedValue<number>;
  gpu_utilization_percent: ObservedValue<number>; memory_utilization_percent: ObservedValue<number>;
  temperature_c: ObservedValue<number>; power_draw_w: ObservedValue<number>; power_limit_w: ObservedValue<number>;
  graphics_clock_mhz: ObservedValue<number>; memory_clock_mhz: ObservedValue<number>;
  fan_speed_percent: ObservedValue<number>; performance_state: ObservedValue<string>;
}
export interface AcceleratorState {
  id: string; node_id: string; status: HardwareStatus; status_reason?: string | null;
  device_index: number; device_uuid: string; pci_bus_id: ObservedValue<string>; name: string; vendor: string;
  architecture: ObservedValue<string>; compute_capability_major: ObservedValue<number>;
  compute_capability_minor: ObservedValue<number>; total_vram_bytes: ObservedValue<number>;
  driver_version: ObservedValue<string>; cuda_driver_version: ObservedValue<string>;
  mig_mode_current: ObservedValue<boolean>; first_seen_at: string; last_seen_at?: string | null;
  inventory_at?: string | null; telemetry?: AcceleratorTelemetry | null;
}
export interface StorageState { id: string; purpose: string; path: string; total_bytes: ObservedValue<number>; used_bytes: ObservedValue<number>; free_bytes: ObservedValue<number>; observed_at: string; }
export interface NodeState {
  id: string; identity_key: string; identity_source: string; hostname: string; display_name: string;
  status: HardwareStatus; status_reason?: string | null; os_name?: string | null; os_version: ObservedValue<string>;
  architecture?: string | null; kernel_version: ObservedValue<string>; cpu_model: ObservedValue<string>;
  logical_cpu_count: ObservedValue<number>; physical_core_count: ObservedValue<number>;
  total_ram_bytes: ObservedValue<number>; available_ram_bytes: ObservedValue<number>; agent_version?: string | null;
  first_seen_at: string; last_seen_at?: string | null; inventory_at?: string | null; hardware_fingerprint?: string | null;
  enabled: boolean; liveness: NodeLiveness; agent_health: "healthy" | "incompatible" | "revoked" | "unknown";
  observation_source: "local_control_plane" | "remote_agent"; protocol_version?: number | null;
  supported_capabilities: string[]; agent_started_at?: string | null; last_heartbeat_at?: string | null;
  last_inventory_received_at?: string | null; last_telemetry_received_at?: string | null;
  inventory_age_seconds?: number | null; telemetry_age_seconds?: number | null;
  last_connection_error?: string | null;
  role?: string | null; labels: Record<string, string | boolean>; production_eligible: boolean;
  lab_eligible: boolean; benchmark_eligible: boolean; environment?: string | null;
  generation: number; decommissioned_at?: string | null; decommission_reason?: string | null;
  decommissioned_by?: string | null;
  storage: StorageState[]; accelerators: AcceleratorState[];
}
export interface HardwareState { overview: { status: HardwareStatus; inventory_state: HardwareStatus; node_count: number; accelerator_count: number; last_inventory_at?: string | null; reason?: string | null; }; nodes: NodeState[]; }

export interface EnrollmentRequest {
  expires_in_seconds: number; display_name?: string; role?: string; labels: Record<string, string | boolean>;
  production_eligible: boolean; lab_eligible: boolean; benchmark_eligible: boolean;
}
export interface EnrollmentCreated {
  id: string; enrollment_token: string; expires_at: string; setup_environment: Record<string, string>;
}
export interface EnrollmentSummary {
  id: string; created_at: string; expires_at: string; used_at?: string | null; revoked_at?: string | null;
  enrolled_node_id?: string | null;
}
export interface NodeCredentialCreated { node_id: string; credential_id: string; node_credential: string; }

export interface NodeLifecycleBlocker {
  code: string; message: string; record_type: string; count: number; resource_ids: string[];
}
export interface NodeLifecyclePreview {
  node_id: string; persisted_identity: string; hostname: string; display_name: string;
  current_enabled: boolean; current_liveness: NodeLiveness; target_enabled: boolean;
  node_generation: number; dependency_digest: string; can_apply: boolean;
  blockers: NodeLifecycleBlocker[];
  agent_evidence_after_enable: "unchanged" | "awaiting_fresh_authenticated_heartbeat";
}
export interface NodeLifecycleChange {
  target_enabled: boolean; expected_generation: number; dependency_digest: string;
  operator: string; reason: string; confirmation: string;
}
export interface NodeLifecycleResult {
  node_id: string; enabled: boolean; generation: number;
  liveness: "offline" | "disabled";
  agent_evidence_state: "unchanged" | "awaiting_fresh_authenticated_heartbeat";
}

export interface NodeDecommissionBlocker {
  code: string; message: string; record_type: string; count: number; resource_ids: string[];
}
export interface NodeDecommissionRecordCount { record_type: string; count: number; action: string; }
export interface NodeDecommissionPreview {
  node_id: string; persisted_identity: string; hostname: string; display_name: string;
  current_state: JsonObject; node_generation: number; dependency_digest: string; safe: boolean;
  blockers: NodeDecommissionBlocker[]; cleanup: NodeDecommissionRecordCount[];
  preserved: NodeDecommissionRecordCount[]; dependent_records: NodeDecommissionRecordCount[];
}
export interface NodeDecommissionResult {
  operation_id: string; node_id: string; persisted_identity: string; status: string;
  decommissioned_at: string; cleanup_summary: Record<string, number>; previous_state: JsonObject;
  credential_revocations: number; idempotent_replay: boolean;
}

export type JsonObject = Record<string, unknown>;
export type ModelLifecycle = "discovered" | "candidate" | "downloading" | "quarantined" | "verified" | "testing" | "approved" | "standby" | "active" | "deprecated" | "archived" | "rejected" | "incompatible" | "security_blocked" | "license_blocked";
export type ArtifactStatus = "remote" | "local" | "verifying" | "verified" | "missing" | "corrupt" | "quarantined" | "archived" | "unreachable";
export interface Page<T> { items: T[]; page: number; page_size: number; total: number; pages: number; }
export interface ModelSummary {
  id: string; key: string; display_name: string; description?: string | null;
  source_type: "huggingface" | "local" | "custom"; upstream_provider: string; upstream_source: string;
  upstream_metadata: JsonObject; local_metadata: JsonObject; interpretation_metadata: JsonObject;
  family?: string | null; modalities: string[]; parameter_metadata: JsonObject; license_metadata: JsonObject;
  lifecycle: ModelLifecycle; deprecated_at?: string | null; revision_count: number; artifact_count: number;
  verification_status: "unknown" | "unverified" | "quarantined" | "verified" | "blocked";
  deployment_status: "not_deployed"; created_at: string; updated_at: string;
}
export interface ModelRevision { id: string; model_id: string; upstream_revision: string; resolved_commit_sha: string; metadata_snapshot: JsonObject; discovered_at: string; approved_at?: string | null; immutable_at: string; deprecated_at?: string | null; archived_at?: string | null; created_at: string; updated_at: string; }
export interface ArtifactLocation { id: string; artifact_id?: string | null; derived_artifact_id?: string | null; storage_root_id: string; relative_path: string; status: ArtifactStatus; size_bytes?: number | null; observed_sha256?: string | null; last_checked_at?: string | null; created_at: string; updated_at: string; }
export interface ModelArtifact { id: string; revision_id: string; filename: string; artifact_type: string; serialization_format: string; sha256: string; size_bytes: number; status: ArtifactStatus; security_status: string; license_status: string; quarantined: boolean; verification_details: JsonObject; verified_at?: string | null; immutable_at?: string | null; deprecated_at?: string | null; archived_at?: string | null; created_at: string; updated_at: string; locations: ArtifactLocation[]; }
export interface DerivedSource { artifact_id: string; sha256: string; ordinal: number; }
export interface DerivedArtifact { id: string; revision_id: string; filename: string; artifact_type: string; sha256: string; size_bytes: number; transformation_type: string; tool: string; tool_version: string; configuration: JsonObject; environment_snapshot: JsonObject; status: ArtifactStatus; immutable_at?: string | null; created_at: string; updated_at: string; sources: DerivedSource[]; locations: ArtifactLocation[]; }
export interface ProjectBinding { capability: string; contract_version: number; binding: { channel: string; priority: string; optional: boolean; migration_support: string; benchmark_suites: string[]; }; }
export interface ProjectSummary { id: string; name: string; description: string; bindings: ProjectBinding[]; notes: string[]; }
export interface SystemMetadata { name: string; version: string; environment: string; api_version: string; milestone: string; production_inference_available: boolean; }

export interface DiscoveryCandidate {
  repository_id: string; resolved_commit_sha?: string | null; access_state: string;
  pipeline_tag?: string | null; library_name?: string | null; tags: string[];
  downloads?: number | null; likes?: number | null; last_modified?: string | null;
  matched_model_id?: string | null; upstream_facts: JsonObject; local_interpretation: JsonObject;
}
export interface UpstreamFile {
  id: string; path: string; size_bytes?: number | null; blob_id?: string | null;
  upstream_sha256?: string | null; file_format: string; role: string; risk_flags: string[];
  metadata_snapshot: JsonObject;
}
export interface UpstreamSnapshot {
  id: string; model_id?: string | null; provider: string; repository_id: string;
  requested_revision: string; resolved_commit_sha: string; access_state: string;
  metadata_snapshot: JsonObject; card_metadata: JsonObject; security_metadata: JsonObject;
  source_updated_at?: string | null; observed_at: string; stale_after: string; stale: boolean;
  files: UpstreamFile[];
}
export interface ArtifactSet {
  id: string; revision_id: string; snapshot_id: string; variant_key: string; label: string;
  selection_reason: string; selected_paths: string[]; total_size_bytes: number; file_count: number;
  availability: string; status: string; completeness: string; security_status: string;
  license_status: string; immutable_at: string; created_at: string; updated_at: string;
}
export interface StorageRoot {
  id: string; compute_node_id: string; name: string; purpose: string; path: string;
  agent_path?: string | null; status: string; writable: boolean; capacity_bytes?: number | null;
  free_bytes?: number | null; reserve_bytes: number; reserve_percent: number;
}
export interface DownloadPlanFile { ordinal: number; path: string; size_bytes: number; upstream_sha256?: string | null; file_format: string; role: string; risk_flags: string[]; }
export interface DownloadPlan {
  id: string; artifact_set_id: string; compute_node_id: string; storage_root_id: string;
  repository_id: string; resolved_commit_sha: string; total_size_bytes: number; file_count: number;
  status: string; idempotency_key: string; preflight: JsonObject; immutable_payload: JsonObject;
  planned_at: string; expires_at: string; immutable_at: string; stale: boolean; files: DownloadPlanFile[];
}
export interface ArtifactJob {
  id: string; plan_id: string; compute_node_id: string; storage_root_id: string; status: string;
  attempt_count: number; progress_bytes: number; total_bytes: number; current_file?: string | null;
  cancel_requested: boolean; quarantine_relative_path?: string | null; promoted_relative_path?: string | null;
  error_code?: string | null; error_message?: string | null; result: JsonObject;
  started_at?: string | null; completed_at?: string | null; created_at: string; updated_at: string;
}

export type CompatibilityStatus = "compatible" | "incompatible" | "unknown" | "requires_probe" | "blocked";
export type RuntimeProbeStatus = "queued" | "preparing" | "loading" | "healthchecking" | "ready" | "unloading" | "completed" | "failed" | "cancelled";
export interface RuntimeEnvironment {
  id: string; name: string; adapter: string; runtime_version: string; image_repository: string;
  image_digest: string; python_version: string; cuda_runtime_version?: string | null;
  package_versions: Record<string, string>; supported_model_types: string[];
  supported_formats: string[]; supported_modalities: string[]; network_policy: string;
  fingerprint: string; immutable_at: string; created_at: string;
}
export interface RuntimeProfile {
  id: string; name: string; runtime_environment_id: string; artifact_set_id: string;
  adapter: string; runtime_version: string; image_digest: string; version: number;
  dtype: string; quantization?: string | null; modality: string; max_sequence_length: number;
  batch_size: number; concurrency: number; device_policy: string;
  gpu_memory_policy: JsonObject; launch_parameters: JsonObject;
  environment_variables: Record<string, string>; trust_remote_code: false; network_egress: false;
  fingerprint: string; health_contract: JsonObject; immutable_at: string; created_at: string;
}
export interface CompatibilityAssessment {
  id: string; artifact_set_id: string; runtime_profile_id: string; compute_node_id: string;
  adapter: string; runtime_version: string; status: CompatibilityStatus;
  static_result: JsonObject; evidence: JsonObject; blockers: string[]; warnings: string[];
  required_approvals: string[]; hardware_facts: JsonObject; artifact_facts: JsonObject;
  environment_fingerprint: string; stale: boolean; stale_reason?: string | null; created_at: string;
}
export interface ExecutionApproval {
  id: string; artifact_set_id: string; scope: string; status: string;
  evidence_fingerprint: string; reason: string; approved_by: string; approved_at: string;
  expires_at?: string | null; revoked_at?: string | null; stale: boolean;
}
export interface RuntimeProbe {
  id: string; artifact_set_id: string; runtime_profile_id: string; compute_node_id: string;
  compatibility_assessment_id: string; execution_approval_id: string; status: RuntimeProbeStatus;
  phase?: string | null; attempt_count: number; cancel_requested: boolean;
  load_result: JsonObject; health_result: JsonObject; inference_result: JsonObject;
  unload_result: JsonObject; measured_resources: JsonObject; runtime_facts: JsonObject;
  environment_fingerprint: string; failure_code?: string | null; failure_message?: string | null;
  started_at?: string | null; finished_at?: string | null; created_at: string; updated_at: string;
}
export interface DeploymentCandidate {
  id: string; artifact_set_id: string; runtime_profile_id: string; compute_node_id: string;
  compatibility_assessment_id: string; runtime_probe_id: string; channel: "lab";
  status: "lab_ready"; production: false; health_contract: JsonObject;
  measured_resources: JsonObject; created_at: string;
}

export interface EmbeddingSpace {
  id: string; identity_digest: string; dimension: number; normalized: boolean;
  migration_class: "requires_reindex"; identity_facts: JsonObject; created_at: string;
}
export interface CapabilityResourceEnvelope {
  id: string; runtime_probe_id: string; accelerator_kind: string; accelerator_uuid: string;
  environment_fingerprint: string; concurrency: number; batch_size: number;
  max_sequence_length: number; baseline_vram_bytes: number; resident_vram_bytes: number;
  peak_vram_bytes: number; required_vram_bytes: number; cold_load_time_ms: number;
  inference_latency_ms: number; stale: boolean; stale_reason?: string | null;
}
export interface ResidencyAllocation {
  id: string; state: string; worker_instance_id?: string | null; load_count: number;
  active_requests: number; measured_resident_vram_bytes: number;
  external_baseline_vram_bytes: number; health: JsonObject;
  resident_since?: string | null; last_used_at?: string | null;
  failure_code?: string | null; failure_message?: string | null;
}
export interface CapabilityDeployment {
  route_generation?: number;
  id: string; capability: string; contract_version: number; deployment_candidate_id: string;
  production_approval_id: string | null; execution_approval_id?: string | null; artifact_set_id: string; runtime_profile_id: string;
  compute_node_id: string; accelerator_id: string; embedding_space: EmbeddingSpace | null;
  resource_envelope: CapabilityResourceEnvelope; residency: ResidencyAllocation;
  channel: string; status: string; production: boolean; health_status: string;
  routing_weight: number; fallback_policy: JsonObject; residency_policy: string;
  keep_warm_seconds: number; max_concurrency: number; max_queue_depth: number;
  config_fingerprint: string; provenance: JsonObject; rollback_policy: JsonObject;
  promoted_at?: string | null; created_at: string;
}
export type CapabilityCategory = "TEXT" | "RAG" | "DOCUMENT" | "VISION" | "AUDIO" | "GENERATION" | "ASSISTANTS";
export interface CapabilityEstate {
  capability: string; version: number; category: CapabilityCategory; purpose: string;
  declared_stability: "stable" | "experimental" | "blocked" | "planned";
  operational_state: string; current_deployment_id?: string | null; model?: string | null;
  revision?: string | null; runtime?: string | null; node?: string | null;
  resource_class: "LIGHT" | "MEDIUM" | "HEAVY" | "EXCLUSIVE_GPU";
  measured_required_vram_bytes?: number | null; consumers: string[]; privacy_class: string;
  evaluation_type: string; evaluation_state: string;
}
export interface InstallationDependency {
  capability: string; version: number; deployment_id: string; channel: string;
  production: boolean; project_consumers: string[]; active_project_consumers: string[];
  project_fit_evidence_ids: string[]; evaluation_run_ids: string[];
  last_used_at?: string | null;
}
export interface ModelInstallationRationale {
  model_id: string; display_name: string; upstream_source: string; installed: boolean;
  installed_bytes: number; dependencies: InstallationDependency[]; can_delete: boolean;
  deletion_blockers: string[];
}
export interface SharedOllamaModel {
  name: string; status: "in_use" | "unclaimed" | "missing" | "managed";
  purpose: string | null; consumers: string[]; stored: boolean; digest: string | null;
  size_bytes: number | null; modified_at: string | null; family: string | null;
  parameter_size: string | null; quantization: string | null; resident: boolean;
  resident_vram_bytes: number | null; resident_until: string | null;
}
export interface SharedOllamaNode {
  node_id: string; node_name: string; observed_at: string | null; received_at: string | null;
  reachable: boolean | null; stored_bytes: number; models: SharedOllamaModel[];
}
export interface SharedOllamaEstate { retention_seconds: number; nodes: SharedOllamaNode[] }
export interface SchedulerBudget {
  compute_node_id: string; node_name: string; accelerator_id: string;
  accelerator_uuid: string; accelerator_name: string; total_vram_bytes: number;
  observed_used_vram_bytes: number; external_vram_bytes: number;
  resident_vram_bytes: number; leased_vram_bytes: number; safety_reserve_bytes: number;
  schedulable_free_vram_bytes: number; pressure: boolean;
  pressure_state: "NORMAL" | "ELEVATED" | "HIGH" | "CRITICAL";
  attribution_confidence: "KNOWN" | "ESTIMATED" | "UNKNOWN";
  observation_state?: "MEASURED" | "STALE" | "UNAVAILABLE" | "CLOCK_SKEW";
  observed_free_vram_bytes?: number | null; telemetry_stale_after_seconds?: number | null;
  invariant_delta_bytes: number; policy_revision: string; observed_at?: string | null;
}
export interface PlacementPlan {
  id?: string | null; deployment_id: string; capability: string; node_id: string;
  accelerator_id: string; policy_revision: string;
  verdict: "ADMIT" | "ADMIT_AFTER_EVICTION" | "QUEUE" | "REJECT_CAPACITY" | "REJECT_HEALTH" | "REJECT_POLICY";
  reason_codes: string[]; required_vram_bytes: number; headroom_before_bytes: number;
  headroom_after_bytes: number; expected_cold_load_ms: number;
  evictions: Array<{ deployment_id: string; capability: string; expected_reclaimed_bytes: number; reason: string }>;
  decision_fingerprint: string; dry_run: boolean; created_at: string;
}
export interface SchedulerPolicy {
  revision: string; active: boolean; configuration: JsonObject; created_at: string;
}
export interface GatewayRequest {
  request_id: string; capability: string; client?: string | null; status: string;
  cold?: boolean | null; queue_time_ms?: number | null; load_time_ms?: number | null;
  inference_time_ms?: number | null; total_latency_ms?: number | null;
  failure_code?: string | null; created_at: string;
}
export interface ServiceClient {
  credential_id?: string | null;
  id: string; name: string; status: string; allowed_capabilities: string[];
  requests_per_minute: number; max_concurrent_requests: number;
  workload_priority: "production" | "interactive" | "background" | "benchmark";
  project_key?: string | null; project_binding_id?: string | null;
  integration_environment?: string | null; purpose?: string | null;
  credential_prefix?: string | null; credential_created_at?: string | null;
  credential_expires_at?: string | null; credential_revoked_at?: string | null;
  last_used_at?: string | null; created_at: string;
}
export interface ServiceClientCreated extends ServiceClient { credential: string; }
export interface ProjectRequirement {
  id: string; capability: string; channel: string; priority: string; migration_support: string;
  deprecated: boolean; deployment_id: string | null; deployment_health: string;
  credential_ready: boolean; connectivity_checked_at: string | null; capability_checked_at: string | null;
  capability_check_request_id: string | null; state: string; blockers: string[];
}
export interface ProjectWorkspaceData {
  id: string; key: string; name: string; description: string; active: boolean;
  owner: string | null; environment: string | null; labels: string[]; source: "operator" | "manifest";
  production_eligible: boolean | null; state: string; requirements: ProjectRequirement[]; clients: ServiceClient[];
}
export interface CredentialHistory {
  id: string; secret_prefix: string; created_at: string; expires_at: string | null;
  superseded_at: string | null; revoked_at: string | null; last_used_at: string | null;
}

export interface SelectedComparisonCreate {
  project_binding_id: string; consumer_client_id: string; suite_revision_id: string;
  current_deployment_id: string; candidate_deployment_id: string; candidate_route_id: string;
  corpus_sha256: string; retrieval_config_sha256: string; current_index_ref: string;
  candidate_index_ref: string; idempotency_key: string;
}
export interface SelectedComparison {
  id: string; project_binding_id: string; consumer_client_id: string; suite_revision_id: string;
  current_deployment_id: string; candidate_deployment_id: string; candidate_route_id: string;
  actor_id: string; pins: Record<string, unknown>; pins_digest: string; status: string; version: number;
  expected_cases: number; current_completed_cases: number; candidate_completed_cases: number;
  claimed_at: string | null; deadline_at: string | null; cancel_requested_at: string | null;
  finished_at: string | null; error_code: string | null; baseline_run_id: string | null;
  candidate_run_id: string | null; evaluation_comparison_id: string | null;
  evaluation_summary?: { comparability: string; eligibility: string; metric_deltas: Record<string, number>; critical_regressions: number } | null;
  created_at: string; updated_at: string; production_promotion_performed: false;
}
export interface CapabilityExperiment {
  id: string; route_key: string; capability: string; contract_version: number;
  capability_deployment_id: string; status: string; purpose: string; deployment: CapabilityDeployment;
}
export interface ProjectFitEvidence {
  id: string; project_key: string; capability: string; environment: string;
  recommendation: "PROMOTION_ELIGIBLE" | "KEEP_LAB" | "BLOCKED" | "REQUIRES_MORE_EVIDENCE";
  evidence_class: "OWNER_PHOTO" | "PUBLIC_PHYSICAL_CAPTURE" | "CATALOG_REFERENCE";
  engineering_integration: "PASS" | "INCOMPLETE" | "BLOCKED";
  production_validation: "DEFERRED_EXTERNAL_VALIDATION" | "REQUIRED" | "SATISFIED";
  production_action: "NONE";
  case_count: number; metric_values: JsonObject; critical_errors: number;
  blockers: string[]; evidence_digest: string; evidence: JsonObject;
  capability_deployment_id?: string | null; created_at: string;
}
export interface ProjectIntegration {
  project_key: string; project_name: string; capability: string; environment: string;
  state: string; purpose: string; client_id: string; client_name: string;
  deployment_id?: string | null; resource_impact_bytes?: number | null;
  usage: { request_volume: number; successful_requests: number; error_count: number;
    last_used_at?: string | null; latency_p50_ms?: number | null; latency_p95_ms?: number | null };
  project_fit?: ProjectFitEvidence | null;
}
export interface GatewayInvokeResponse {
  capability: "rag.embedding@1"; dimension: 1024; normalized: true;
  embedding_space_id: string; data: number[][]; request_id: string;
  execution: { cold: boolean; node: string; residency: string; load_count: number; timings: {
    gateway_ms: number; queue_ms: number; load_ms: number; inference_ms: number; total_ms: number;
  } }; usage: { input_count: number; input_tokens: number };
}
export interface GatewayExecutionSummary {
  cold: boolean; node: string; residency: string; load_count: number;
  timings: { total_ms: number; inference_ms: number; load_ms: number; gateway_ms: number };
}
export interface OCRInvokeResponse {
  capability: "document.ocr@1"; text: string; pages: Array<{ page: 1; width: number; height: number }>;
  confidence?: number | null; request_id: string; execution: GatewayExecutionSummary;
}
export interface VisionEmbeddingResponse {
  capability: "vision.embedding@1"; dimension: number; normalized: true;
  embedding_space_id: string; data: number[][]; request_id: string;
  execution: GatewayExecutionSummary;
}
export interface SpeechTranscriptionResponse {
  capability: "speech.transcription@1"; text: string; language: string;
  duration_seconds: number; segments: Array<{ start_seconds: number; end_seconds: number; text: string }>;
  request_id: string; execution: GatewayExecutionSummary;
}
export interface ProductionApproval {
  id: string; deployment_candidate_id: string; capability_contract_id: string;
  artifact_set_id: string; runtime_profile_id: string; compute_node_id: string;
  deployment_config: JsonObject; supply_chain_evidence: JsonObject;
  evidence_fingerprint: string; status: string; approved_by: string; reason: string;
  approved_at: string; revoked_at?: string | null; stale: boolean;
}

export interface LifecyclePolicy {
  id: string; key: string; revision: number; scope: string; requirements: JsonObject;
  fingerprint: string; active: boolean; created_by: string; created_at: string;
}
export interface LifecycleSubject {
  id: string; target_type: string; target_ref: string; environment: string; state: string;
  version: number; superseded_by_ref?: string | null; created_at: string; updated_at: string;
}
export interface LifecycleApproval {
  id: string; policy_revision_id: string; policy_key: string; policy_revision: number;
  version: number; subject_id?: string | null; target_type: string; target_ref: string;
  environment: string; requested_transition: string; evidence_snapshot: {
    declared: JsonObject; resolved: JsonObject;
  }; evidence_fingerprint: string; status: string; blockers: string[]; warnings: string[];
  requested_by: string; approved_by?: string | null; reason: string;
  expires_at?: string | null; stale_at?: string | null; decided_at?: string | null; created_at: string;
}
export interface PromotionPlan {
  id: string; approval_request_id: string; subject_id: string; current_state: string;
  desired_state: string; migration_class: string; candidate_deployment_id?: string | null;
  rollback_target_ref: string; project_consumers: string[]; affected_identities: JsonObject;
  impact_analysis: JsonObject; migration_id?: string | null; canary_strategy: JsonObject;
  drain_strategy: JsonObject; health_gates: JsonObject; automatic_abort_conditions: string[];
  plan_fingerprint: string; status: string; version: number; created_by: string;
  approved_by?: string | null; immutable_at?: string | null; created_at: string;
}
export interface LifecycleOperation {
  id: string; promotion_plan_id: string; version: number; stage: string; idempotency_key: string;
  expected_subject_version: number; requester: string; approver: string; executor: string;
  failure_code?: string | null; failure_details: JsonObject; rollback_duration_ms?: number | null;
  started_at: string; finished_at?: string | null; canary?: {
    id: string; mode: string; traffic_percent: number; target_request_count: number;
    request_count: number; error_count: number; latency_p95_ms?: number | null;
    status: string; abort_trigger?: string | null; thresholds: JsonObject;
  } | null;
}
export interface RetentionPolicy {
  id: string; key: string; revision: number; minimum_rollback_days: number;
  requirements: JsonObject; fingerprint: string; active: boolean; created_by: string; created_at: string;
}
export interface CleanupPlan {
  id: string; target_type: string; target_ref: string; action: string;
  dependencies: Array<{ type: string; ref: string; blocking: boolean; state?: string }>;
  dependency_digest: string; reclaimable_bytes: number; retention_state: string;
  blockers: string[]; status: string; created_by: string; created_at: string;
  executed_at?: string | null;
}
export interface LifecycleEvent {
  id: string; event_type: string; object_type: string; object_ref: string;
  from_state?: string | null; to_state?: string | null; actor: string; actor_role: string;
  policy_revision_id?: string | null; evidence_ids: string[]; reason: string;
  change_id: string; details: JsonObject; occurred_at: string;
}

export interface EvaluationSuite {
  id: string; project_id: string; key: string; name: string; description: string;
  latest_revision_id: string; latest_revision: string; case_count: number;
  critical_case_count: number; created_at: string;
}
export interface EvaluationRun {
  id: string; project_id: string; suite_revision_id: string; target_kind: "current" | "shadow";
  target_index_ref: string; embedding_space_ref: string; capability_deployment_id?: string | null;
  status: string; corpus_revision: string; retrieval_config_digest: string;
  environment_fingerprint: JsonObject; environment_digest: string; expected_cases: number;
  completed_cases: number; error_count: number; aggregate_metrics: Record<string, number>;
  started_at?: string | null; completed_at?: string | null; created_at: string;
}
export interface EvaluationCaseResult {
  id: string; run_id: string; case_id: string; case_key: string; critical: boolean;
  ranked_results: Array<{ chunk_id: string; document_id?: string | null; score: number }>;
  relevant_results: string[]; first_relevant_rank?: number | null;
  metrics: Record<string, number>; latency_ms: number; error_code?: string | null;
}
export interface EvaluationComparison {
  id: string; project_id: string; baseline_run_id: string; candidate_run_id: string;
  comparability: string; comparability_evidence: JsonObject; metric_deltas: Record<string, number>;
  improved_cases: number; unchanged_cases: number; regressed_cases: number;
  critical_regressions: number; case_comparisons: Array<{ case_id: string; case_key: string;
    critical: boolean; classification: string; first_relevant_rank_before?: number | null;
    first_relevant_rank_after?: number | null }>;
  promotion_eligibility: string; eligibility_evidence: JsonObject; created_at: string;
}
export interface RetrievalCandidatePool {
  id: string; project_id: string; suite_revision_id: string; evaluation_case_id: string;
  source_embedding_space: string; source_index_ref: string; corpus_revision: string;
  retrieval_config_digest: string; candidate_count: number;
  ordered_candidates: Array<{ id: string; document_id?: string | null; score: number; content_sha256: string }>;
  fingerprint: string; created_at: string; immutable_at: string;
}
export interface RetrievalPipelineIdentity {
  id: string; project_id: string; embedding_space_ref: string; sparse_config_digest: string;
  fusion_config_digest: string; reranker_deployment_id?: string | null;
  reranker_config_digest?: string | null; candidate_k: number; output_k: number;
  identity_digest: string; configuration: JsonObject; migration_class: string;
  created_at: string; immutable_at: string;
}
export interface RerankingRun {
  id: string; project_id: string; suite_revision_id: string; pipeline_identity_id: string;
  control_pipeline_identity_id: string; reranker_deployment_id?: string | null; status: string;
  corpus_revision: string; candidate_pool_set_fingerprint: string;
  environment_fingerprint: JsonObject; environment_digest: string; expected_cases: number;
  completed_cases: number; error_count: number; aggregate_metrics: Record<string, number>;
  latency_metrics: Record<string, number>; started_at?: string | null;
  completed_at?: string | null; created_at: string;
}
export interface DiscoveryAssessment {
  id: string; model_id?: string | null; upstream_snapshot_id: string; candidate_key: string;
  repository_id: string; resolved_commit_sha: string; artifact_evidence: JsonObject;
  security_state: JsonObject; license_state: JsonObject; gpu_fit: JsonObject; status: string;
  rationale: string; evidence_fingerprint: string; created_at: string; immutable_at: string;
}
export interface ModelComparisonCandidate {
  candidate_key: string; label: string; status: "evaluated" | "blocked" | "unknown";
  evaluation_run_id?: string | null; candidate_deployment_id?: string | null;
  embedding_space?: string | null; artifact_size_bytes?: number | null;
  quality_metrics?: Record<string, number> | null; metric_deltas: Record<string, number>;
  critical_regressions?: number | null; case_outcomes?: { improved: number; unchanged: number; regressed: number } | null;
  comparability?: string; latency_ms: Record<string, number>; resource_evidence: JsonObject;
  migration_impact: JsonObject; security_state: JsonObject; provenance: JsonObject; blockers: string[];
}
export interface ModelComparison {
  id: string; project_id: string; capability_contract_id: string; suite_revision_id: string;
  current_run_id: string; title: string; candidates: ModelComparisonCandidate[];
  comparability: string; evidence_fingerprint: string; created_at: string;
}
export interface AdvisorRecommendation {
  id: string; comparison_id: string; project_id: string; capability_contract_id: string;
  policy_id: string; candidate_key: string; current_deployment_id?: string | null;
  candidate_deployment_id?: string | null; current_embedding_space: string;
  candidate_embedding_space?: string | null; verdict: "KEEP_CURRENT" | "KEEP_CURRENT_EMBEDDING_ADD_RERANKER_CANDIDATE" | "PROMOTION_ELIGIBLE" | "PROMOTION_NOT_RECOMMENDED" | "REQUIRES_MORE_EVIDENCE";
  confidence: "HIGH" | "MEDIUM" | "LOW"; evidence_level: string;
  quality_deltas: Record<string, number>; latency_deltas: JsonObject; resource_deltas: JsonObject;
  migration_impact: JsonObject; security_state: JsonObject; key_improvements: string[];
  blockers: string[]; policy_snapshot: JsonObject; evidence_fingerprint: string;
  status: string; generated_at: string; dismissed_at?: string | null;
  dismissed_by?: string | null; dismissal_reason?: string | null;
}
export interface EmbeddingMigration {
  id: string; project_id: string; source_embedding_space: string;
  target_embedding_space_id: string; source_index_ref: string; target_index_ref: string;
  corpus_revision: string; status: string; total_chunks: number; completed_chunks: number;
  failed_chunks: number; retried_chunks: number; batch_size: number; concurrency: number;
  priority: "background"; preflight_evidence: JsonObject; progress_evidence: JsonObject;
  validation_evidence: JsonObject; operational_metrics: JsonObject;
  evaluation_eligibility: boolean; cancel_requested: boolean; failure_code?: string | null;
  failure_message?: string | null; started_at?: string | null; finished_at?: string | null;
  created_at: string; updated_at: string;
}

export interface MigrationPlan {
  id: string; project_id: string; project_binding_id: string; capability_contract_id: string;
  migration_class: "TRANSPARENT" | "BEHAVIORAL" | "REQUIRES_REINDEX" | "SCHEMA_BREAKING";
  environment: "LAB" | "PRODUCTION"; state: string; version: number; generation: number;
  adapter: { key: string; version: string; fingerprint: string; operations: string[] };
  source_identity: JsonObject; target_identity: JsonObject; source_data_target: string;
  target_shadow_target: string; source_space_ref: string; target_space_id: string;
  corpus_revision: string; migration_policy_revision: string; validation_policy_revision_id: string;
  lifecycle_approval_id: string; promotion_plan_id?: string | null; rollback_target_ref: string;
  total_expected_items: number; completed_items: number; failed_items: number;
  retryable_items: number; permanent_failed_items: number; batch_size: number;
  priority: "BACKGROUND"; rollback_retention_days: number; plan_fingerprint: string;
  approval_fingerprint: string; failure_code?: string | null; failure_details: JsonObject;
  last_cursor?: string | null; cancel_requested: boolean; started_at?: string | null;
  completed_at?: string | null; immutable_at: string; created_at: string; updated_at: string;
}
export interface MigrationValidationSnapshot {
  id: string; migration_plan_id: string; generation: number; expected_count: number;
  actual_count: number; missing_count: number; duplicate_count: number; malformed_count: number;
  non_finite_count: number; wrong_dimension_count: number; content_hash_mismatch_count: number;
  wrong_space_count: number; comparable: boolean; critical_regressions: number; passed: boolean;
  technical_cutover_eligible: boolean; project_promotion_eligible: boolean; blockers: string[];
  target_fingerprint: string; snapshot_fingerprint: string; evidence: JsonObject; created_at: string;
}
export interface MigrationCutoverOperation {
  id: string; migration_plan_id: string; stage: string; generation: number; source_before: string;
  target_after: string; external_state_fingerprint: string; health_evidence: JsonObject;
  failure_code?: string | null; failure_details: JsonObject; switch_duration_ms?: number | null;
  rollback_duration_ms?: number | null; started_at: string; finished_at?: string | null;
}
export interface MigrationEvent {
  id: string; migration_plan_id: string; operation_id?: string | null; event_type: string;
  before_state?: string | null; after_state?: string | null; actor: string; reason: string;
  policy_revision: string; evidence_refs: string[]; source_identity: JsonObject;
  target_identity: JsonObject; generation: number; change_id: string; details: JsonObject;
  occurred_at: string;
}

export type SLOState = "HEALTHY" | "AT_RISK" | "BREACHED" | "INSUFFICIENT_DATA" | "STALE" | "DISABLED";
export type OperationalAlertState = "PENDING" | "FIRING" | "ACKNOWLEDGED" | "RESOLVED" | "SUPPRESSED";

export interface SLOEvaluation {
  id: string; policy_id: string; policy_key: string; policy_revision: number; sli_key: string;
  environment: string; objective: number; observed_value?: number | null;
  threshold_ms?: number | null; sample_count: number; good_count: number; bad_count: number;
  state: SLOState; window_start: string; window_end: string; observed_at: string;
  freshness_seconds?: number | null; allowed_bad?: number | null; consumed_bad?: number | null;
  remaining_bad?: number | null; short_burn_rate?: number | null; long_burn_rate?: number | null;
  evidence: JsonObject;
}
export interface OperationalAlert {
  id: string; rule_id: string; fingerprint: string; alert_type: string; severity: string;
  state: OperationalAlertState; source: string; subject_type: string; subject_ref: string;
  summary: string; details: JsonObject; first_seen_at: string; last_seen_at: string;
  firing_at?: string | null; acknowledged_at?: string | null; acknowledged_by?: string | null;
  resolved_at?: string | null; suppressed_until?: string | null; occurrence_count: number;
}
export interface CapacitySnapshot {
  id: string; observed_at: string; received_at: string; node_id: string; node_name: string;
  accelerator_id?: string | null; gpu_total_bytes?: number | null; gpu_observed_bytes?: number | null;
  gpu_external_bytes?: number | null; gpu_managed_resident_bytes?: number | null;
  gpu_leased_bytes?: number | null; gpu_reserve_bytes?: number | null;
  gpu_schedulable_bytes?: number | null; pressure_state: string;
  system_ram_total_bytes?: number | null; system_ram_available_bytes?: number | null;
  storage_total_bytes?: number | null; storage_free_bytes?: number | null;
  availability: string; freshness_seconds: number;
}
export interface ActiveSchedulerLease {
  lease_id: string; project_id: string | null; node_id: string | null;
  accelerator_id: string; deployment_id: string;
  lease_state: "PENDING" | "GRANTED" | "ACTIVE" | "RELEASING";
  workload_status: "QUEUED" | "RUNNING" | "UNKNOWN";
  priority: string;
  lease_type: "RESIDENCY_RESERVATION" | "REQUEST_EXECUTION" | "LOAD_TRANSITION" | "UNKNOWN";
  reserved_vram_bytes: number; materialized_vram_bytes: number;
  created_at: string; acquired_at: string | null; heartbeat_at: string | null; expires_at: string;
}
export interface ActiveSchedulerLeaseInventory {
  observed_at: string; completeness: "COMPLETE" | "TRUNCATED";
  limit: number; returned_count: number; leases: ActiveSchedulerLease[];
}
export interface OperationalIncident {
  id: string; fingerprint: string; title: string; state: string; severity: string;
  root_subject_type: string; root_subject_ref: string;
  correlation: "RELATED" | "LIKELY_ROOT" | "DOWNSTREAM" | "UNKNOWN";
  first_seen_at: string; last_seen_at: string; resolved_at?: string | null;
}
export interface OperationsOverview {
  status: "HEALTHY" | "DEGRADED" | "OBSERVABILITY_DEGRADED"; observed_at: string;
  active_alerts: OperationalAlert[]; slo_evaluations: SLOEvaluation[];
  capacity: CapacitySnapshot[]; capability_health: JsonObject[]; project_health: JsonObject[];
  recent_failures: JsonObject[]; history_available: boolean;
}

export interface AuditTimelineEvent {
  id: string; sequence: number; occurred_at: string; correlation_id: string;
  actor_type: string; actor_id: string; action: string;
  resource_type: string; resource_id: string | null; outcome: string;
}
export interface AuditTimelineQuery {
  principal?: string; action?: string; resource?: string; outcome?: string;
  occurred_after?: string; occurred_before?: string; correlation_id?: string;
  limit: number; cursor?: string;
}
export interface AuditTimelineResponse {
  events: AuditTimelineEvent[]; next_cursor: string | null; limit: number;
}


export type RecoveryAssetClass = "AUTHORITATIVE" | "REBUILDABLE" | "EPHEMERAL" | "EXTERNAL" | "SECRET";
export type BackupState = "PLANNED" | "CREATING" | "CREATED" | "VERIFYING" | "VERIFIED" | "FAILED" | "EXPIRED" | "DELETED";
export type RestoreState =
  | "PLANNED" | "PREFLIGHT" | "RESTORING_DATABASE" | "RESTORING_CONFIGURATION"
  | "REHYDRATING_ARTIFACTS" | "RECONCILING" | "VALIDATING" | "READY" | "FAILED"
  | "MANUAL_INTERVENTION_REQUIRED";
export type RecoveryReadinessState =
  | "PROTECTED" | "REHYDRATABLE" | "ROTATION_REQUIRED" | "EXTERNAL_DEPENDENCY" | "UNPROTECTED";

export interface RecoveryPolicy {
  id: string; key: string; name: string; revision: number; asset_class: RecoveryAssetClass;
  backup_method: string; retention_days: number; minimum_verified_backups: number;
  rpo_seconds?: number | null; rto_target_seconds?: number | null; restore_verification: string;
  encryption_required: boolean; external_dependency: boolean; rehydration_allowed: boolean;
  secret_class?: string | null; rationale: string; active: boolean; fingerprint: string;
  created_by: string; created_at: string;
}
export interface RecoveryAsset {
  id: string; key: string; name: string; asset_class: RecoveryAssetClass; owner: string;
  location: string; backup_method: string; restore_method: string; rebuild_method?: string | null;
  rpo_seconds?: number | null; readiness: RecoveryReadinessState; dependencies: string[];
  notes: string; policy_key: string; updated_at: string;
}
export interface BackupManifestEntry {
  id: string; logical_asset_type: string; object_name: string; relative_path: string;
  size_bytes: number; sha256: string; source_generation: string; schema_version?: string | null;
  dependency_refs: JsonObject;
}
export interface BackupSet {
  id: string; backup_id: string; state: BackupState; policy_key: string; policy_revision: number;
  modelforge_version: string; modelforge_commit?: string | null; schema_revision?: string | null;
  environment_fingerprint: JsonObject; database_identity: JsonObject; destination_root: string;
  manifest_relative_path?: string | null; manifest_sha256?: string | null;
  included_asset_classes: string[]; excluded_asset_classes: string[]; payload_bytes: number;
  encrypted: boolean; encryption_algorithm?: string | null; encryption_key_id?: string | null;
  verification_details: JsonObject; verified_at?: string | null; failure_code?: string | null;
  failure_reason?: string | null; milestone?: string | null; legal_hold: boolean;
  restore_eligible: boolean; reason: string; created_by: string; started_at?: string | null;
  completed_at?: string | null; expires_at?: string | null; created_at: string;
  entries: BackupManifestEntry[];
}
export interface RecoveryRetentionDecision {
  backup_id: string; current_state: BackupState; decision: "RETAIN" | "EXPIRE";
  reason: "ACTIVE_RESTORE_IN_PROGRESS" | "LEGAL_HOLD" | "MILESTONE" | "MINIMUM_VERIFIED_BACKUPS"
    | "RETENTION_NOT_REACHED" | "RETENTION_ELIGIBLE";
  expires_at?: string | null;
}
export interface RecoveryRetentionPreview {
  observed_at: string; policy_key: string; policy_revision: number;
  minimum_verified_backups: number; active_restore_in_progress: boolean;
  retained_backup_ids: string[]; expiring_backup_ids: string[];
  decisions: RecoveryRetentionDecision[];
}
export interface RestorePlan {
  id: string; backup_set_id: string; backup_id: string; mode: string; state: string;
  target_environment: string; target_label: string; database_destination_redacted: string;
  artifact_strategy: string; secret_strategy: string; node_strategy: string;
  expected_modelforge_version?: string | null; preflight: JsonObject;
  validation_requirements: JsonObject; fingerprint: string; reason: string; created_by: string;
  created_at: string;
}
export interface RestoreOperation {
  id: string; plan_id: string; backup_set_id: string; backup_id: string; state: RestoreState;
  mode: string; attempt: number; idempotency_key: string; preflight_result: JsonObject;
  phase_durations: Record<string, number>; source_fingerprint: JsonObject;
  restored_fingerprint: JsonObject; fingerprint_diff: JsonObject; validation_result: JsonObject;
  rpo_seconds?: number | null; rto_seconds?: number | null; failure_code?: string | null;
  failure_reason?: string | null; started_at: string; updated_at: string; ready_at?: string | null;
}
export interface RestoreOperationEvent {
  id: string; restore_operation_id: string; from_state?: string | null; to_state: string;
  phase: string; actor: string; reason: string; evidence: JsonObject; occurred_at: string;
}
export interface ArtifactRecovery {
  id: string; restore_operation_id?: string | null; artifact_set_id: string;
  model_revision_id: string; recovery_class: string; state: string;
  upstream_repository?: string | null; upstream_commit_sha?: string | null;
  target_storage_root_id: string; expected_files: JsonObject[]; verified_files: JsonObject[];
  bytes_total: number; bytes_recovered: number; download_plan_id?: string | null;
  artifact_job_id?: string | null; lineage: JsonObject; duration_seconds?: number | null;
  failure_code?: string | null; failure_reason?: string | null; started_at: string;
  completed_at?: string | null;
}
export interface RecoveryReadinessEntry {
  asset_key: string; asset_name: string; asset_class: RecoveryAssetClass;
  readiness: RecoveryReadinessState; policy_key: string; rpo_seconds?: number | null;
  detail: string;
}
export interface RecoveryDashboard {
  observed_at: string; point_in_time_support: "SUPPORTED" | "NOT_SUPPORTED";
  latest_verified_backup_id?: string | null; latest_verified_backup_at?: string | null;
  latest_verified_backup_age_seconds?: number | null;
  latest_verified_schema_revision?: string | null; backup_states: Record<string, number>;
  verified_backup_count: number; stale_backup: boolean;
  backup_staleness_threshold_seconds: number; last_restore_rehearsal_at?: string | null;
  last_restore_rehearsal_state?: string | null; observed_restore_seconds?: number | null;
  observed_rpo_seconds?: number | null; protected_asset_count: number;
  unprotected_assets: string[]; readiness: RecoveryReadinessEntry[]; coverage_ratio: number;
  estimated_protected_bytes: number; estimated_rehydratable_bytes: number;
  destination_capacity_bytes?: number | null; destination_free_bytes?: number | null;
}
export interface BackupCapacityEstimate {
  bytes_to_copy: number; bytes_manifest_only: number; estimated_protected_bytes: number;
  available_bytes?: number | null; capacity_bytes?: number | null; sufficient: boolean;
  detail: string;
}

export type ManagedOperatorRole = "viewer" | "operator" | "admin";
export interface ManagedOperatorCredential {
  id: string;
  expires_at: string;
  revoked_at: string | null;
  superseded_at: string | null;
  last_used_at: string | null;
  activated: boolean;
  usable: boolean;
}
export interface ManagedOperatorIdentity {
  source: "managed";
  subject: string;
  slug: string;
  role: ManagedOperatorRole;
  enabled: boolean;
  version: number;
  created_at: string;
  credentials: ManagedOperatorCredential[];
}
export interface ManagedOperatorCatalog {
  revision: number;
  initialized: boolean;
  identities: ManagedOperatorIdentity[];
  deployment_identities: {
    source: "deployment";
    subject: string;
    role: ManagedOperatorRole;
    credential_id: string;
    expires_at: string;
  }[];
}
export interface ManagedOperatorChanged {
  revision: number;
  identity: ManagedOperatorIdentity;
}
export interface ManagedOperatorIssued extends ManagedOperatorChanged {
  one_time_key: string;
}
export interface SecretSlotMetadata {
  slot: "huggingface_control_plane"; revision: number; source: "deployment" | "managed";
  state: "deployment" | "pending" | "active" | "revoked" | "quarantined";
  configured: boolean; consumer: "huggingface_control_plane_metadata"; application_mode: "new_requests";
  root_key_available: boolean; candidate_version: number | null; active_version: number | null;
  node_credentials_managed: false;
  versions: { version: number; key_id: string; created_at: string; revoked_at: string | null; test_status: "untested" | "passed" | "failed"; tested_at: string | null; test_code: string | null }[];
}
export interface SecretSlotCatalog {
  slot: SecretSlotMetadata;
  deployment_secrets: { key: string; configured: boolean; consumer: string; application_mode: "restart_required"; editable: false }[];
}
export type SecretSlotMutation = { expected_revision: number; reason: string } & ({ action: "set"; value: string } | { action: "test" | "activate"; version: number } | { action: "revoke"; confirm_slot: "huggingface_control_plane" });

export interface ProductionApprovalCreate {
  capability: "rag.embedding";
  contract_version: 1;
  approved_by: string;
  reason: string;
  supply_chain_review: {
    exact_revision_reviewed: boolean; artifact_hashes_reviewed: boolean;
    safetensors_only: boolean; remote_code_required: boolean; pickle_present: boolean;
    scanner_evidence_reviewed: boolean; provenance_complete: boolean;
    runtime_offline_reviewed: boolean; dependency_provenance_reviewed: boolean;
    license_reviewed: boolean; license_identifier: string;
  };
  deployment_config: { capability: "rag.embedding@1"; max_concurrency: number };
}

/** Consumed declarations from CapabilityContractManifest; these are targets, not observations. */
export interface CapabilityContractRecord {
  key: string; version: number; description: string;
  stable_deployment: JsonObject | null;
  contract: {
    capability: string; version: number; description: string;
    modalities: { input: string[]; output: string[] };
    upgrade_class: "transparent" | "behavioral" | "requires_reindex" | "schema_breaking";
    vector?: { dimensionality: number | null; normalized: boolean | null; cross_deployment_compatible: boolean } | null;
    slo: { latency_p95_ms?: number | null; availability_percent?: number | null; max_concurrency?: number | null };
    privacy: { classification: string; allow_persistence: boolean; allow_logging_payloads: boolean; allow_network_egress: boolean };
    resources: { accelerator_required: boolean; minimum_vram_mb?: number | null; cpu_fallback_allowed: boolean };
    fallback: { allowed: boolean; mode: string; capability?: string | null };
    production_priority: string; default_residency: string;
    estate: { category: string; purpose: string; stability: string; resource_class: string; evaluation_type: string; consumers: string[] };
  };
}

export type LabCapability = "rag.embedding" | "rag.reranking" | "document.ocr" | "vision.embedding" | "speech.transcription";
export type LabInput =
  | { capability: "rag.embedding"; payload: { input: string | string[]; input_type?: "raw" | "query" | "document" } }
  | { capability: "rag.reranking"; payload: { query: string; documents: { id: string; text: string }[]; top_n: number } }
  | { capability: "document.ocr"; payload: { content_base64: string; media_type: "image/png" | "image/jpeg"; language_hint?: "nl" | "en" | "auto" } }
  | { capability: "vision.embedding"; payload: { items: ({ text: string } | { image_base64: string; media_type: "image/png" | "image/jpeg" })[] } }
  | { capability: "speech.transcription"; payload: { audio_base64: string; media_type?: "audio/wav"; language?: "nl" | "en" | "fr" | "auto" } };
export interface LabTarget { deployment_candidate_id: string; artifact_set_id: string; runtime_profile_id: string; compute_node_id: string; execution_approval_id: string; }
export interface LabLimits { timeout_seconds: number; queue_timeout_seconds: number; retention_seconds: number; max_output_bytes: number; concurrency: 1; }
export interface LabPreflightRequest { target: LabTarget; input: LabInput; contract_version: 1; limits: LabLimits; }
export interface LabBinding extends LabTarget {
  compatibility_assessment_id: string; runtime_probe_id: string; capability: string; contract_version: 1;
  runtime_profile_fingerprint: string; assessment_fingerprint: string; approval_evidence_fingerprint: string;
  probe_environment_fingerprint: string; accelerator_id: string | null;
}
export interface LabPreflightResponse {
  input_summary: { sha256: string; item_count: number; encoded_bytes: number };
  binding: LabBinding | null; limits: LabLimits; blockers: string[]; checks_passed: boolean;
  execution_started: false; permission_granted: false;
}

export interface LabExecutionStartRequest extends LabPreflightRequest {
  deployment_id: string;
  experiment_route_id: string;
}
export type LabExecutionStatus =
  | "accepted" | "preparing" | "queued" | "running" | "cancel_requested"
  | "completed" | "failed" | "cancelled" | "interrupted";
export interface LabExecutionRunResponse {
  id: string;
  capability: "rag.embedding@1";
  status: LabExecutionStatus;
  target_snapshot: JsonObject;
  input_summary: { sha256: string; item_count: number; encoded_bytes: number };
  output_metadata: JsonObject | null;
  worker_observations: JsonObject | null;
  failure_code: string | null;
  input_payload_expires_at: string;
  retention_seconds: number;
  created_at: string;
  started_at: string | null;
  cancellation_requested_at: string | null;
  cancellation_acknowledged_at: string | null;
  finished_at: string | null;
}

export interface BenchmarkSuite {
  id: string; key: string; revision: string | number; capability: string;
  dataset_revision: string; definition: JsonObject; immutable_at: string;
}
export type BenchmarkRunStatus = "accepted" | "running" | "cancel_requested" | "completed" | "failed" | "cancelled" | "interrupted";
export interface BenchmarkGatewayObservation {
  cold: boolean | null; queue_time_ms: number | null; load_time_ms: number | null;
  inference_time_ms: number | null; total_latency_ms: number | null; created_at: string;
  finished_at: string | null; input_count: number;
}
export interface BenchmarkAttempt {
  case_id: string; lab_run_id: string; status: string; failure_code: string | null;
  gateway: BenchmarkGatewayObservation; worker_observations: Record<string, unknown>;
}
export interface BenchmarkLatencyMetric { p50: number | null; p95: number | null; samples: number; }
export interface BenchmarkMetrics {
  initial_request_latency_ms: number | null;
  cold_load_latency_ms: BenchmarkLatencyMetric;
  warm_latency_ms: BenchmarkLatencyMetric;
  total_latency_ms: BenchmarkLatencyMetric;
  throughput: {
    successful_vectors_per_inference_second: number | null; inference_samples: number;
    measured_vectors: number; successful_vectors_coverage: number | null;
    successful_calls_per_observed_second: number | null; observed_elapsed_ms: number | null;
  };
  failures: { attempted: number; failed: number; rate: number | null };
  gpu_vram: {
    telemetry_status: "MEASURED" | "UNKNOWN"; vram_status: "MEASURED" | "UNKNOWN";
    gpu_utilization_status: "MEASURED" | "UNKNOWN"; source: string | null; measured_samples: number;
    peak_used_vram_bytes: number | null; peak_process_used_vram_bytes: number | null;
    minimum_free_vram_bytes: number | null; peak_gpu_utilization_percent: number | null;
    target_matched_samples: number; target_accelerator_uuid: string | null;
  };
  quality: { status: "UNKNOWN"; metrics: { recall_at_k: null; mrr: null; ndcg_at_k: null }; reason: string };
  environment_comparable: boolean;
}
export interface BenchmarkRunResponse {
  id: string; capability: string; suite_id: string; capability_deployment_id: string;
  status: BenchmarkRunStatus;
  contract: {
    deployment_id: string; model_revision_sha: string | null; artifact_sha256: string | null;
    suite_key: string; suite_revision: string | number; dataset_revision: string;
    environment: JsonObject | null; started_at: string | null; completed_at: string | null;
  };
  target_snapshot: JsonObject;
  progress: { completed_invocations: number; total_invocations: 4; active_case: string | null };
  results: { execution: { next_case_index: number; active_case: string | null; active_lab_run_id: string | null; attempts: BenchmarkAttempt[] }; metrics: BenchmarkMetrics };
  failure_code: string | null; cancellation_requested_at: string | null;
  created_at: string; completed_at: string | null;
}
export interface BenchmarkRunHistoryPage {
  runs: BenchmarkRunResponse[]; nextCursor: string | null;
}
export interface BenchmarkRunCreate {
  capability: "rag.embedding@1"; suite_id: string; target: LabTarget;
  deployment_id: string; experiment_route_id: string;
}


export interface ServingTransitionSelection {
  current_deployment_id: string;
  candidate_deployment_id: string;
  production_approval_id: string;
  expected_route_generation: number;
  comparison_ids: Record<string, string>;
}
export interface SelectedModelReplacementPreview {
  comparison_id: string;
  capability_contract_id: string | null;
  current_deployment_id: string;
  candidate_deployment_id: string;
  route_generation: number | null;
  same_embedding_space: boolean;
  affected_bindings: Array<{ project_binding_id: string; project_id: string; project_name: string; comparison_id: string | null; comparison_status: string | null; eligible: boolean }>;
  production_approvals: Array<{ id: string; approved_by: string; approved_at: string; evidence_fingerprint: string }>;
  blockers: Array<{ code: string; message: string; project_binding_id: string | null }>;
  selection: ServingTransitionSelection | null;
  production_validation_required: "SATISFIED";
  production_promotion_performed: false;
}

export type PortfolioRepositoryClassification = "local_model" | "hosted_model" | "gateway" | "mixed" | "model_management" | "runtime_observer" | "non_ai" | "unknown";
export interface PortfolioCodeEvidence {
  path: string;
  signal: "provider_dependency" | "inference_callsite" | "model_configuration" | "capability_client" | "runtime_declaration" | "model_management" | "runtime_observer";
  capabilities: string[];
}
export interface PortfolioRuntimeEvidence {
  component: string;
  state: "running" | "stopped" | "unknown";
  observed_at: string;
  observation_source: "container_inventory" | "health_probe";
  git_revision: string | null;
  image_digest: string | null;
}
export interface PortfolioRepository {
  id: string;
  project_key: string | null;
  project_name: string | null;
  project_id: string | null;
  source_system: string;
  external_repository_id: string;
  slug: string;
  default_branch: string;
  head_sha: string;
  classification: PortfolioRepositoryClassification;
  code_evidence: PortfolioCodeEvidence[];
  runtime_evidence: PortfolioRuntimeEvidence[];
  observed_at: string;
  snapshot_id: string;
  snapshot_digest: string;
  pending_head_sha: string | null;
  pending_default_branch: string | null;
  pending_project_key: string | null;
  pending_classification: PortfolioRepositoryClassification | null;
  pending_code_evidence: PortfolioCodeEvidence[];
  pending_observed_at: string | null;
  pending_snapshot_id: string | null;
  pending_snapshot_digest: string | null;
  last_seen_at: string;
  stale_at: string | null;
}
export interface PortfolioInventoryResponse { repositories: PortfolioRepository[]; }
