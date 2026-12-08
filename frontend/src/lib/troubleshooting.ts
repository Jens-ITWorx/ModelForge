import type {
  ArtifactJob, BackupSet, CapacitySnapshot, CapabilityDeployment, CompatibilityAssessment, GatewayRequest, OperationalAlert,
  HardwareState, MigrationCutoverOperation, MigrationPlan, RecoveryDashboard, RuntimeProbe, SchedulerBudget,
  SecretSlotCatalog,
} from "../types";
import type { ProjectWorkspaceView } from "../model-management-types";

export type DiagnosisState = "ISSUE_OBSERVED" | "NO_TYPED_FAILURE_OBSERVED" | "UNKNOWN";
export type EvidenceRead<T> =
  | { state: "loaded"; value: T }
  | {
    state: "unknown";
    reason: "read_failed" | "admin_required" | "identity_unavailable";
    errorCode?: string;
    correlationId?: string;
  };

export interface TroubleshootingEvidence {
  hardware: EvidenceRead<HardwareState>;
  capacity: EvidenceRead<CapacitySnapshot[]>;
  scheduler: EvidenceRead<SchedulerBudget[]>;
  artifactJobs: EvidenceRead<ArtifactJob[]>;
  operationalAlerts: EvidenceRead<OperationalAlert[]>;
  assessments: EvidenceRead<CompatibilityAssessment[]>;
  probes: EvidenceRead<RuntimeProbe[]>;
  deployments: EvidenceRead<CapabilityDeployment[]>;
  projects: EvidenceRead<ProjectWorkspaceView[]>;
  secretSlots: EvidenceRead<SecretSlotCatalog>;
  gatewayRequests: EvidenceRead<GatewayRequest[]>;
  backups: EvidenceRead<BackupSet[]>;
  recovery: EvidenceRead<RecoveryDashboard>;
  migrations: EvidenceRead<MigrationPlan[]>;
  cutovers: EvidenceRead<MigrationCutoverOperation[]>;
}

export interface TroubleshootingCheck {
  id: string;
  title: string;
  state: DiagnosisState;
  evidence: string[];
  nextAction: string;
  runbook: { label: string; href: string };
}

const repositoryDoc = (path: string) => `https://git.example.com/example/modelforge/src/branch/master/docs/${path}`;
const runbooks = {
  nodes: { label: "Node offline runbook", href: repositoryDoc("operations/RUNBOOK_NODE_OFFLINE.md") },
  gpu: { label: "NVML troubleshooting", href: repositoryDoc("TROUBLESHOOTING.md#nvidia_nvml_unavailable") },
  capacity: { label: "GPU pressure runbook", href: repositoryDoc("operations/RUNBOOK_GPU_PRESSURE.md") },
  artifacts: { label: "Artifact loss runbook", href: repositoryDoc("operations/RUNBOOK_ARTIFACT_LOSS.md") },
  runtime: { label: "Runtime failure runbook", href: repositoryDoc("operations/RUNBOOK_RUNTIME_FAILURE.md") },
  credentials: { label: "Credential troubleshooting", href: repositoryDoc("TROUBLESHOOTING.md#401-capability_not_authorized") },
  backups: { label: "Backup failure runbook", href: repositoryDoc("operations/RUNBOOK_BACKUP_FAILURE.md") },
  migrations: { label: "Migration failure runbook", href: repositoryDoc("operations/RUNBOOK_MIGRATION_FAILURE.md") },
};

function diagnosis(
  id: string,
  title: string,
  issues: string[],
  hasUnknownEvidence: boolean,
  evidence: string[],
  nextAction: string,
  runbook: TroubleshootingCheck["runbook"],
): TroubleshootingCheck {
  return {
    id,
    title,
    state: issues.length ? "ISSUE_OBSERVED" : hasUnknownEvidence ? "UNKNOWN" : "NO_TYPED_FAILURE_OBSERVED",
    evidence: issues.length ? [...issues, ...evidence].slice(0, 6) : evidence.slice(0, 6),
    nextAction,
    runbook,
  };
}

function readUnknown<T>(read: EvidenceRead<T>): boolean {
  return read.state === "unknown";
}

function readUnavailable<T>(name: string, read: EvidenceRead<T>): string | null {
  if (read.state === "loaded") return null;
  if (read.reason === "admin_required") return `${name} requires a verified administrator session.`;
  if (read.reason === "identity_unavailable") return `${name} was not queried because the session role could not be verified.`;
  const failure = [
    read.errorCode ? `error_code=${read.errorCode}` : null,
    read.correlationId ? `correlation_id=${read.correlationId}` : null,
  ].filter((value): value is string => value !== null);
  return `${name} did not load${failure.length ? ` (${failure.join(", ")})` : ""}; no state is inferred.`;
}

function readSummary<T>(name: string, read: EvidenceRead<T>, describeLoaded: (value: T) => string): string {
  return read.state === "loaded" ? describeLoaded(read.value) : readUnavailable(name, read) ?? `${name} did not load.`;
}

function nodeCheck(read: EvidenceRead<HardwareState>): TroubleshootingCheck {
  const runbook = runbooks.nodes;
  const nextAction = "Check the exact node heartbeat, agent connectivity, and enrollment before restarting the agent.";
  if (read.state === "unknown") {
    return diagnosis("nodes", "Node liveness", [], true, ["Hardware evidence did not load; current node state is unknown."], nextAction, runbook);
  }
  const nodes = read.value.nodes;
  if (!nodes.length) {
    return diagnosis("nodes", "Node liveness", [], true, ["No node records were returned; liveness cannot be inferred."], nextAction, runbook);
  }
  const issues: string[] = [];
  const uncertain: string[] = [];
  let incomplete = false;
  for (const [label, status] of [["hardware", read.value.overview.status], ["inventory", read.value.overview.inventory_state]] as const) {
    if (["missing", "unavailable", "degraded"].includes(status)) {
      issues.push(`Hardware ${label} overview: status=${status}.`);
    } else if (status !== "active") {
      incomplete = true;
      uncertain.push(`Hardware ${label} overview has no current positive status: ${status}.`);
    }
  }
  for (const node of nodes) {
    const reportedFailure = node.liveness === "stale" || node.liveness === "offline"
      || ["missing", "unavailable", "degraded"].includes(node.status)
      || node.agent_health === "incompatible" || node.agent_health === "revoked";
    if (reportedFailure) {
      issues.push(`Node ${node.display_name} (${node.id}): status=${node.status}, liveness=${node.liveness}, agent_health=${node.agent_health}.`);
    } else if (node.enabled && node.liveness === "online" && node.status === "active" && node.agent_health === "healthy") {
      continue;
    } else {
      incomplete = true;
      uncertain.push(`Node ${node.display_name} (${node.id}) has a non-current or unknown state: status=${node.status}, liveness=${node.liveness}, enabled=${node.enabled}, agent_health=${node.agent_health}.`);
    }
  }
  return diagnosis("nodes", "Node liveness", issues, incomplete, uncertain, nextAction, runbook);
}

function gpuCheck(read: EvidenceRead<HardwareState>): TroubleshootingCheck {
  const runbook = runbooks.gpu;
  const nextAction = "Inspect the agent-side NVIDIA driver, NVML, and device injection; this API cannot expose an unpublished startup failure code.";
  if (read.state === "unknown") {
    return diagnosis("gpu", "GPU telemetry and NVML", [], true, ["Hardware evidence did not load; no NVML conclusion is available."], nextAction, runbook);
  }
  const accelerators = read.value.nodes.flatMap((node) => node.accelerators);
  if (!accelerators.length) {
    return diagnosis("gpu", "GPU telemetry and NVML", [], true, ["No accelerator inventory was returned; this does not distinguish a CPU-only node from an unpublished NVML startup failure."], nextAction, runbook);
  }
  const issues: string[] = [];
  const uncertain: string[] = [];
  let incomplete = false;
  for (const gpu of accelerators) {
    if (["missing", "unavailable", "degraded"].includes(gpu.status)) {
      issues.push(`Accelerator ${gpu.id} on node ${gpu.node_id}: status=${gpu.status}${gpu.status_reason ? ` (${gpu.status_reason})` : ""}.`);
    } else if (gpu.status === "unknown") {
      incomplete = true;
      uncertain.push(`Accelerator ${gpu.id} reports status=unknown.`);
    }
    if (!gpu.telemetry) {
      incomplete = true;
      uncertain.push(`Accelerator ${gpu.id} has no telemetry record.`);
      continue;
    }
    const measurements = Object.entries(gpu.telemetry).filter(([key]) => key !== "observed_at");
    if (!measurements.length) incomplete = true;
    for (const [name, raw] of measurements) {
      const observation = raw as { availability?: string; value?: unknown };
      if (observation.availability === "unavailable" || observation.availability === "temporarily_failed") {
        issues.push(`Accelerator ${gpu.id} ${name}: telemetry availability=${observation.availability}.`);
      } else if (observation.availability === "unknown"
        || (observation.availability === "known" && observation.value == null)) {
        incomplete = true;
        uncertain.push(`Accelerator ${gpu.id} ${name}: telemetry availability=${observation.availability ?? "missing"}.`);
      } else if (!(["known", "unsupported"].includes(observation.availability ?? ""))) {
        incomplete = true;
        uncertain.push(`Accelerator ${gpu.id} ${name}: unrecognized telemetry availability=${observation.availability ?? "missing"}.`);
      }
    }
  }
  return diagnosis("gpu", "GPU telemetry and NVML", issues, incomplete,
    issues.length ? uncertain : [`${accelerators.length} accelerator record(s) returned; startup diagnostics are not part of the hardware API.`, ...uncertain], nextAction, runbook);
}

function capacityCheck(capacity: EvidenceRead<CapacitySnapshot[]>, scheduler: EvidenceRead<SchedulerBudget[]>): TroubleshootingCheck {
  const runbook = runbooks.capacity;
  const nextAction = "Compare the latest observed capacity with scheduler pressure and inspect unrelated host GPU workloads before changing placement.";
  if (capacity.state === "unknown" || scheduler.state === "unknown") {
    return diagnosis("capacity", "Capacity and scheduler", [], true,
      [readSummary("Capacity snapshots", capacity, (value) => `${value.length} capacity snapshot(s) loaded.`),
        readSummary("Scheduler budget evidence", scheduler, (value) => `${value.length} scheduler budget(s) loaded.`)],
      nextAction, runbook);
  }
  let incomplete = capacity.value.length === 0 || scheduler.value.length === 0;
  const issues: string[] = [];
  const uncertain: string[] = [];
  for (const item of capacity.value) {
    if (item.availability === "STALE" || item.availability === "UNAVAILABLE") {
      issues.push(`Capacity snapshot ${item.id} for ${item.node_name}: availability=${item.availability}, freshness_seconds=${item.freshness_seconds}.`);
    } else if (item.availability !== "KNOWN") {
      incomplete = true;
      uncertain.push(`Capacity snapshot ${item.id} for ${item.node_name}: unrecognized availability=${item.availability}.`);
    }
    if (item.pressure_state === "HIGH" || item.pressure_state === "CRITICAL") {
      issues.push(`Capacity snapshot ${item.id} for ${item.node_name}: pressure_state=${item.pressure_state}.`);
    } else if (!["NORMAL", "ELEVATED"].includes(item.pressure_state)) {
      incomplete = true;
      uncertain.push(`Capacity snapshot ${item.id} for ${item.node_name}: pressure_state=${item.pressure_state}.`);
    }
  }
  for (const item of scheduler.value) {
    if (item.pressure || item.pressure_state === "HIGH" || item.pressure_state === "CRITICAL") {
      issues.push(`Scheduler budget for ${item.node_name} (${item.accelerator_id}): pressure=${item.pressure}, pressure_state=${item.pressure_state}.`);
    } else if (!["NORMAL", "ELEVATED"].includes(item.pressure_state)) {
      incomplete = true;
      uncertain.push(`Scheduler budget for ${item.node_name} (${item.accelerator_id}): pressure_state=${item.pressure_state}.`);
    }
    if (item.attribution_confidence === "UNKNOWN") {
      incomplete = true;
      uncertain.push(`Scheduler budget for ${item.node_name} (${item.accelerator_id}): attribution_confidence=UNKNOWN.`);
    }
  }
  return diagnosis("capacity", "Capacity and scheduler", issues, incomplete,
    issues.length ? uncertain : [`${capacity.value.length} capacity snapshot(s) and ${scheduler.value.length} scheduler budget(s) were returned.`, ...uncertain], nextAction, runbook);
}

function artifactCheck(read: EvidenceRead<ArtifactJob[]>, alerts: EvidenceRead<OperationalAlert[]>): TroubleshootingCheck {
  const runbook = runbooks.artifacts;
  const nextAction = "Open the exact failed artifact job and compare its reported code and digest with the immutable download plan.";
  const issues: string[] = [];
  const uncertain = [readUnavailable("Artifact job evidence", read), readUnavailable("Artifact integrity alerts", alerts)].filter((value): value is string => value !== null);
  if (read.state === "loaded") {
    issues.push(...read.value.filter((job) => job.status === "failed" || Boolean(job.error_code)).map((job) =>
      `Artifact job ${job.id}: status=${job.status}, error_code=${job.error_code ?? "not supplied"}.`));
  }
  if (alerts.state === "loaded") {
    issues.push(...alerts.value.filter((alert) => alert.alert_type === "ARTIFACT_INTEGRITY" && ["PENDING", "FIRING", "ACKNOWLEDGED"].includes(alert.state)).map((alert) =>
      `Artifact integrity alert ${alert.id}: subject_ref=${alert.subject_ref}, state=${alert.state}, last_seen_at=${alert.last_seen_at}.`));
  }
  const noFailuresEvidence = read.state === "loaded" ? [`${read.value.length} artifact job record(s) returned.`] : [];
  return diagnosis("artifacts", "Artifact jobs and integrity alerts", issues, uncertain.length > 0,
    issues.length ? uncertain : [...noFailuresEvidence, ...uncertain], nextAction, runbook);
}

function runtimeCheck(evidence: Pick<TroubleshootingEvidence, "assessments" | "probes" | "deployments">): TroubleshootingCheck {
  const runbook = runbooks.runtime;
  const nextAction = "Inspect the exact assessment and probe; verify the artifact, profile, node, approval, and environment fingerprints before another probe.";
  const issues: string[] = [];
  let incomplete = readUnknown(evidence.assessments) || readUnknown(evidence.probes) || readUnknown(evidence.deployments);
  const uncertain: string[] = [];
  let observations = 0;
  const assessmentUnavailable = readUnavailable("Compatibility assessments", evidence.assessments);
  const probeUnavailable = readUnavailable("Runtime probes", evidence.probes);
  const deploymentUnavailable = readUnavailable("Capability deployments", evidence.deployments);
  if (assessmentUnavailable) uncertain.push(assessmentUnavailable);
  if (probeUnavailable) uncertain.push(probeUnavailable);
  if (deploymentUnavailable) uncertain.push(deploymentUnavailable);
  if (evidence.assessments.state === "loaded") {
    observations += evidence.assessments.value.length;
    for (const item of evidence.assessments.value) {
      if (item.stale) { incomplete = true; uncertain.push(`Compatibility assessment ${item.id} is stale.`); }
      if (!item.stale && (item.status === "incompatible" || item.status === "blocked")) {
        issues.push(`Compatibility assessment ${item.id}: status=${item.status}, blockers=${item.blockers.join(", ") || "none listed"}.`);
      } else if (item.status !== "compatible" || item.stale) {
        incomplete = true;
        uncertain.push(`Compatibility assessment ${item.id}: status=${item.status}; current compatibility is unknown.`);
      }
    }
  }
  if (evidence.probes.state === "loaded") {
    observations += evidence.probes.value.length;
    for (const item of evidence.probes.value) {
      if (item.status === "failed" || item.failure_code) {
        issues.push(`Runtime probe ${item.id}: status=${item.status}, failure_code=${item.failure_code ?? "not supplied"}.`);
      } else if (!["ready", "completed", "cancelled"].includes(item.status)) {
        incomplete = true;
        uncertain.push(`Runtime probe ${item.id}: status=${item.status}; the probe has not reached a conclusive state.`);
      }
    }
  }
  if (evidence.deployments.state === "loaded") {
    observations += evidence.deployments.value.length;
    for (const item of evidence.deployments.value) {
      if (["unhealthy", "unavailable", "degraded"].includes(item.health_status) || item.residency.failure_code) {
        issues.push(`Deployment ${item.id} (${item.capability}): health_status=${item.health_status}, residency_failure=${item.residency.failure_code ?? "none"}.`);
      } else if (item.health_status !== "healthy") {
        incomplete = true;
        uncertain.push(`Deployment ${item.id} (${item.capability}): health_status=${item.health_status}.`);
      }
    }
  }
  if (!observations) incomplete = true;
  return diagnosis("runtime", "Runtime compatibility and probes", issues, incomplete,
    issues.length ? uncertain : [`${observations} typed compatibility, probe, or deployment record(s) returned; successful historical probes do not prove current runtime health.`, ...uncertain], nextAction, runbook);
}

function credentialCheck(evidence: Pick<TroubleshootingEvidence, "projects" | "secretSlots" | "gatewayRequests">): TroubleshootingCheck {
  const runbook = runbooks.credentials;
  const nextAction = "Review the exact project requirement and credential scope; do not copy or log secret material.";
  const issues: string[] = [];
  let incomplete = readUnknown(evidence.projects) || readUnknown(evidence.secretSlots) || readUnknown(evidence.gatewayRequests);
  const uncertain: string[] = [];
  const projectsUnavailable = readUnavailable("Project credential readiness", evidence.projects);
  const secretsUnavailable = readUnavailable("Secret slot metadata", evidence.secretSlots);
  const gatewayUnavailable = readUnavailable("Gateway credential records", evidence.gatewayRequests);
  if (projectsUnavailable) uncertain.push(projectsUnavailable);
  if (secretsUnavailable) uncertain.push(secretsUnavailable);
  if (gatewayUnavailable) uncertain.push(gatewayUnavailable);
  let observations = 0;
  if (evidence.projects.state === "loaded") {
    const requirements = evidence.projects.value.flatMap((project) => project.requirements.map((requirement) => ({ project, requirement })));
    observations += requirements.length;
    for (const { project, requirement } of requirements) {
      if (!requirement.credential_ready) {
        issues.push(`Project ${project.key}, requirement ${requirement.id} (${requirement.capability}): credential_ready=false.`);
      }
    }
  }
  if (evidence.secretSlots.state === "loaded") {
    const failedTests = evidence.secretSlots.value.slot.versions.filter((version) => version.test_status === "failed");
    observations += evidence.secretSlots.value.slot.versions.length + 1;
    for (const version of failedTests) {
      issues.push(`Secret slot ${evidence.secretSlots.value.slot.slot}: version ${version.version} test_status=failed.`);
    }
  }
  if (evidence.gatewayRequests.state === "loaded") {
    observations += evidence.gatewayRequests.value.length;
    for (const request of evidence.gatewayRequests.value) {
      if (request.failure_code === "CAPABILITY_NOT_AUTHORIZED") {
        issues.push(`Gateway request ${request.request_id} (${request.capability}): failure_code=CAPABILITY_NOT_AUTHORIZED.`);
      }
    }
  }
  if (!observations) incomplete = true;
  return diagnosis("credentials", "Credential metadata", issues, incomplete,
    issues.length ? uncertain : [`${observations} project requirement, secret-slot, or gateway record(s) returned; this metadata is not a live credential test.`, ...uncertain], nextAction, runbook);
}

function backupCheck(recovery: EvidenceRead<RecoveryDashboard>, backups: EvidenceRead<BackupSet[]>): TroubleshootingCheck {
  const runbook = runbooks.backups;
  const nextAction = "Read the backup failure code and verification evidence, correct its recorded cause, then create and verify a fresh backup.";
  if (recovery.state === "unknown" || backups.state === "unknown") {
    return diagnosis("backups", "Backup and recovery", [], true,
      [readSummary("Recovery dashboard", recovery, () => "Recovery dashboard loaded."),
        readSummary("Backup set evidence", backups, (value) => `${value.length} backup set(s) loaded.`)], nextAction, runbook);
  }
  const issues: string[] = [];
  let incomplete = false;
  if (recovery.value.stale_backup) {
    issues.push(`Recovery dashboard: stale_backup=true; latest_verified_backup_id=${recovery.value.latest_verified_backup_id ?? "none"}.`);
  }
  if (!recovery.value.latest_verified_backup_id && recovery.value.verified_backup_count === 0) {
    issues.push("Recovery dashboard: no verified backup is recorded.");
  } else if (!recovery.value.latest_verified_backup_id && recovery.value.verified_backup_count > 0) {
    incomplete = true;
  }
  for (const item of backups.value) {
    if (item.state === "FAILED" || item.failure_code) {
      issues.push(`Backup ${item.backup_id} (${item.id}): state=${item.state}, failure_code=${item.failure_code ?? "not supplied"}.`);
    }
  }
  return diagnosis("backups", "Backup and recovery", issues, incomplete,
    issues.length ? (incomplete ? ["Recovery dashboard backup identity and count disagree; the current backup state is unknown."] : [])
      : [`${recovery.value.verified_backup_count} verified backup(s) recorded; no failed backup set appears in ${backups.value.length} returned record(s).`], nextAction, runbook);
}

function migrationCheck(migrations: EvidenceRead<MigrationPlan[]>, cutovers: EvidenceRead<MigrationCutoverOperation[]>): TroubleshootingCheck {
  const runbook = runbooks.migrations;
  const nextAction = "Review the exact plan and cutover evidence, confirm external alias truth, and follow the migration runbook before changing state.";
  if (migrations.state === "unknown" || cutovers.state === "unknown") {
    return diagnosis("migrations", "Migration plans and cutovers", [], true,
      [readSummary("Migration plan evidence", migrations, (value) => `${value.length} migration plan(s) loaded.`),
        readSummary("Cutover evidence", cutovers, (value) => `${value.length} cutover record(s) loaded.`)], nextAction, runbook);
  }
  const issues = [
    ...migrations.value.filter((plan) => ["FAILED", "VALIDATION_FAILED", "MANUAL_INTERVENTION_REQUIRED"].includes(plan.state) || Boolean(plan.failure_code)).map((plan) =>
      `Migration plan ${plan.id}: state=${plan.state}, failure_code=${plan.failure_code ?? "not supplied"}.`),
    ...cutovers.value.filter((operation) => operation.stage === "FAILED" || Boolean(operation.failure_code)).map((operation) =>
      `Cutover ${operation.id} for plan ${operation.migration_plan_id}: stage=${operation.stage}, failure_code=${operation.failure_code}.`),
  ];
  return diagnosis("migrations", "Migration plans and cutovers", issues, false,
    issues.length ? [] : [`${migrations.value.length} plan(s) and ${cutovers.value.length} cutover record(s) returned; no failure code was recorded.`], nextAction, runbook);
}

export function diagnoseTroubleshooting(evidence: TroubleshootingEvidence): TroubleshootingCheck[] {
  return [
    nodeCheck(evidence.hardware),
    gpuCheck(evidence.hardware),
    capacityCheck(evidence.capacity, evidence.scheduler),
    artifactCheck(evidence.artifactJobs, evidence.operationalAlerts),
    runtimeCheck(evidence),
    credentialCheck(evidence),
    backupCheck(evidence.recovery, evidence.backups),
    migrationCheck(evidence.migrations, evidence.cutovers),
  ];
}
