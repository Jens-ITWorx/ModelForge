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
  nodes: { label: "Runbook rekennode offline", href: repositoryDoc("operations/RUNBOOK_NODE_OFFLINE.md") },
  gpu: { label: "Probleemoplossing NVML", href: repositoryDoc("TROUBLESHOOTING.md#nvidia_nvml_unavailable") },
  capacity: { label: "Runbook GPU-druk", href: repositoryDoc("operations/RUNBOOK_GPU_PRESSURE.md") },
  artifacts: { label: "Runbook verlies van artefacten", href: repositoryDoc("operations/RUNBOOK_ARTIFACT_LOSS.md") },
  runtime: { label: "Runbook runtimestoring", href: repositoryDoc("operations/RUNBOOK_RUNTIME_FAILURE.md") },
  credentials: { label: "Probleemoplossing toegangsgegevens", href: repositoryDoc("TROUBLESHOOTING.md#401-capability_not_authorized") },
  backups: { label: "Runbook mislukte back-up", href: repositoryDoc("operations/RUNBOOK_BACKUP_FAILURE.md") },
  migrations: { label: "Runbook mislukte migratie", href: repositoryDoc("operations/RUNBOOK_MIGRATION_FAILURE.md") },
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
  if (read.reason === "admin_required") return `${name} vereist een geverifieerde beheerderssessie.`;
  if (read.reason === "identity_unavailable") return `${name} is niet opgevraagd omdat de sessierol niet geverifieerd kon worden.`;
  const failure = [
    read.errorCode ? `error_code=${read.errorCode}` : null,
    read.correlationId ? `correlation_id=${read.correlationId}` : null,
  ].filter((value): value is string => value !== null);
  return `${name} kon niet geladen worden${failure.length ? ` (${failure.join(", ")})` : ""}; er wordt geen status afgeleid.`;
}

function readSummary<T>(name: string, read: EvidenceRead<T>, describeLoaded: (value: T) => string): string {
  return read.state === "loaded" ? describeLoaded(read.value) : readUnavailable(name, read) ?? `${name} kon niet geladen worden.`;
}

function nodeCheck(read: EvidenceRead<HardwareState>): TroubleshootingCheck {
  const runbook = runbooks.nodes;
  const nextAction = "Controleer de exacte heartbeat van de rekennode, de agentverbinding en de enrollment voordat je de agent herstart.";
  if (read.state === "unknown") {
    return diagnosis("nodes", "Bereikbaarheid van rekennodes", [], true, ["Hardwarebewijs kon niet geladen worden; de huidige status van de rekennode is onbekend."], nextAction, runbook);
  }
  const nodes = read.value.nodes;
  if (!nodes.length) {
    return diagnosis("nodes", "Bereikbaarheid van rekennodes", [], true, ["Er zijn geen rekennoderecords teruggegeven; bereikbaarheid kan niet worden afgeleid."], nextAction, runbook);
  }
  const issues: string[] = [];
  const uncertain: string[] = [];
  let incomplete = false;
  for (const [label, status] of [["hardware", read.value.overview.status], ["inventaris", read.value.overview.inventory_state]] as const) {
    if (["missing", "unavailable", "degraded"].includes(status)) {
      issues.push(`Hardwareoverzicht ${label}: status=${status}.`);
    } else if (status !== "active") {
      incomplete = true;
      uncertain.push(`Hardwareoverzicht ${label} heeft geen actuele positieve status: ${status}.`);
    }
  }
  for (const node of nodes) {
    const reportedFailure = node.liveness === "stale" || node.liveness === "offline"
      || ["missing", "unavailable", "degraded"].includes(node.status)
      || node.agent_health === "incompatible" || node.agent_health === "revoked";
    if (reportedFailure) {
      issues.push(`Rekennode ${node.display_name} (${node.id}): status=${node.status}, liveness=${node.liveness}, agent_health=${node.agent_health}.`);
    } else if (node.enabled && node.liveness === "online" && node.status === "active" && node.agent_health === "healthy") {
      continue;
    } else {
      incomplete = true;
      uncertain.push(`Rekennode ${node.display_name} (${node.id}) heeft een verouderde of onbekende status: status=${node.status}, liveness=${node.liveness}, enabled=${node.enabled}, agent_health=${node.agent_health}.`);
    }
  }
  return diagnosis("nodes", "Bereikbaarheid van rekennodes", issues, incomplete, uncertain, nextAction, runbook);
}

function gpuCheck(read: EvidenceRead<HardwareState>): TroubleshootingCheck {
  const runbook = runbooks.gpu;
  const nextAction = "Controleer aan de agentzijde de NVIDIA-driver, NVML en device-injectie; deze API kan een niet-gepubliceerde opstartfoutcode niet tonen.";
  if (read.state === "unknown") {
    return diagnosis("gpu", "GPU-telemetrie en NVML", [], true, ["Hardwarebewijs kon niet geladen worden; er is geen NVML-conclusie beschikbaar."], nextAction, runbook);
  }
  const accelerators = read.value.nodes.flatMap((node) => node.accelerators);
  if (!accelerators.length) {
    return diagnosis("gpu", "GPU-telemetrie en NVML", [], true, ["Er is geen acceleratorinventaris teruggegeven; hieruit is niet op te maken of het een rekennode zonder GPU is of een niet-gepubliceerde NVML-opstartfout."], nextAction, runbook);
  }
  const issues: string[] = [];
  const uncertain: string[] = [];
  let incomplete = false;
  for (const gpu of accelerators) {
    if (["missing", "unavailable", "degraded"].includes(gpu.status)) {
      issues.push(`Accelerator ${gpu.id} op rekennode ${gpu.node_id}: status=${gpu.status}${gpu.status_reason ? ` (${gpu.status_reason})` : ""}.`);
    } else if (gpu.status === "unknown") {
      incomplete = true;
      uncertain.push(`Accelerator ${gpu.id} meldt status=unknown.`);
    }
    if (!gpu.telemetry) {
      incomplete = true;
      uncertain.push(`Accelerator ${gpu.id} heeft geen telemetrierecord.`);
      continue;
    }
    const measurements = Object.entries(gpu.telemetry).filter(([key]) => key !== "observed_at");
    if (!measurements.length) incomplete = true;
    for (const [name, raw] of measurements) {
      const observation = raw as { availability?: string; value?: unknown };
      if (observation.availability === "unavailable" || observation.availability === "temporarily_failed") {
        issues.push(`Accelerator ${gpu.id} ${name}: telemetriebeschikbaarheid=${observation.availability}.`);
      } else if (observation.availability === "unknown"
        || (observation.availability === "known" && observation.value == null)) {
        incomplete = true;
        uncertain.push(`Accelerator ${gpu.id} ${name}: telemetriebeschikbaarheid=${observation.availability ?? "ontbreekt"}.`);
      } else if (!(["known", "unsupported"].includes(observation.availability ?? ""))) {
        incomplete = true;
        uncertain.push(`Accelerator ${gpu.id} ${name}: onbekende telemetriebeschikbaarheid=${observation.availability ?? "ontbreekt"}.`);
      }
    }
  }
  return diagnosis("gpu", "GPU-telemetrie en NVML", issues, incomplete,
    issues.length ? uncertain : [`${accelerators.length} acceleratorrecord(s) teruggegeven; opstartdiagnostiek maakt geen deel uit van de hardware-API.`, ...uncertain], nextAction, runbook);
}

function capacityCheck(capacity: EvidenceRead<CapacitySnapshot[]>, scheduler: EvidenceRead<SchedulerBudget[]>): TroubleshootingCheck {
  const runbook = runbooks.capacity;
  const nextAction = "Vergelijk de laatst waargenomen capaciteit met de plannerdruk en controleer andere GPU-workloads op de host voordat je de plaatsing wijzigt.";
  if (capacity.state === "unknown" || scheduler.state === "unknown") {
    return diagnosis("capacity", "Capaciteit en planner", [], true,
      [readSummary("Capaciteitssnapshots", capacity, (value) => `${value.length} capaciteitssnapshot(s) geladen.`),
        readSummary("Plannerbudgetbewijs", scheduler, (value) => `${value.length} plannerbudget(ten) geladen.`)],
      nextAction, runbook);
  }
  let incomplete = capacity.value.length === 0 || scheduler.value.length === 0;
  const issues: string[] = [];
  const uncertain: string[] = [];
  for (const item of capacity.value) {
    if (item.availability === "STALE" || item.availability === "UNAVAILABLE") {
      issues.push(`Capaciteitssnapshot ${item.id} voor ${item.node_name}: availability=${item.availability}, freshness_seconds=${item.freshness_seconds}.`);
    } else if (item.availability !== "KNOWN") {
      incomplete = true;
      uncertain.push(`Capaciteitssnapshot ${item.id} voor ${item.node_name}: onbekende availability=${item.availability}.`);
    }
    if (item.pressure_state === "HIGH" || item.pressure_state === "CRITICAL") {
      issues.push(`Capaciteitssnapshot ${item.id} voor ${item.node_name}: pressure_state=${item.pressure_state}.`);
    } else if (!["NORMAL", "ELEVATED"].includes(item.pressure_state)) {
      incomplete = true;
      uncertain.push(`Capaciteitssnapshot ${item.id} voor ${item.node_name}: pressure_state=${item.pressure_state}.`);
    }
  }
  for (const item of scheduler.value) {
    if (item.pressure || item.pressure_state === "HIGH" || item.pressure_state === "CRITICAL") {
      issues.push(`Plannerbudget voor ${item.node_name} (${item.accelerator_id}): pressure=${item.pressure}, pressure_state=${item.pressure_state}.`);
    } else if (!["NORMAL", "ELEVATED"].includes(item.pressure_state)) {
      incomplete = true;
      uncertain.push(`Plannerbudget voor ${item.node_name} (${item.accelerator_id}): pressure_state=${item.pressure_state}.`);
    }
    if (item.attribution_confidence === "UNKNOWN") {
      incomplete = true;
      uncertain.push(`Plannerbudget voor ${item.node_name} (${item.accelerator_id}): attribution_confidence=UNKNOWN.`);
    }
  }
  return diagnosis("capacity", "Capaciteit en planner", issues, incomplete,
    issues.length ? uncertain : [`${capacity.value.length} capaciteitssnapshot(s) en ${scheduler.value.length} plannerbudget(ten) teruggegeven.`, ...uncertain], nextAction, runbook);
}

function artifactCheck(read: EvidenceRead<ArtifactJob[]>, alerts: EvidenceRead<OperationalAlert[]>): TroubleshootingCheck {
  const runbook = runbooks.artifacts;
  const nextAction = "Open de exacte mislukte artefacttaak en vergelijk de gemelde code en digest met het onveranderlijke downloadplan.";
  const issues: string[] = [];
  const uncertain = [readUnavailable("Bewijs van artefacttaken", read), readUnavailable("Integriteitswaarschuwingen voor artefacten", alerts)].filter((value): value is string => value !== null);
  if (read.state === "loaded") {
    issues.push(...read.value.filter((job) => job.status === "failed" || Boolean(job.error_code)).map((job) =>
      `Artefacttaak ${job.id}: status=${job.status}, error_code=${job.error_code ?? "niet meegegeven"}.`));
  }
  if (alerts.state === "loaded") {
    issues.push(...alerts.value.filter((alert) => alert.alert_type === "ARTIFACT_INTEGRITY" && ["PENDING", "FIRING", "ACKNOWLEDGED"].includes(alert.state)).map((alert) =>
      `Integriteitswaarschuwing voor artefact ${alert.id}: subject_ref=${alert.subject_ref}, state=${alert.state}, last_seen_at=${alert.last_seen_at}.`));
  }
  const noFailuresEvidence = read.state === "loaded" ? [`${read.value.length} artefacttaakrecord(s) teruggegeven.`] : [];
  return diagnosis("artifacts", "Artefacttaken en integriteitswaarschuwingen", issues, uncertain.length > 0,
    issues.length ? uncertain : [...noFailuresEvidence, ...uncertain], nextAction, runbook);
}

function runtimeCheck(evidence: Pick<TroubleshootingEvidence, "assessments" | "probes" | "deployments">): TroubleshootingCheck {
  const runbook = runbooks.runtime;
  const nextAction = "Controleer de exacte beoordeling en probe; verifieer de fingerprints van artefact, profiel, rekennode, goedkeuring en omgeving voordat je opnieuw een probe uitvoert.";
  const issues: string[] = [];
  let incomplete = readUnknown(evidence.assessments) || readUnknown(evidence.probes) || readUnknown(evidence.deployments);
  const uncertain: string[] = [];
  let observations = 0;
  const assessmentUnavailable = readUnavailable("Compatibiliteitsbeoordelingen", evidence.assessments);
  const probeUnavailable = readUnavailable("Runtimeprobes", evidence.probes);
  const deploymentUnavailable = readUnavailable("Capability-uitrols", evidence.deployments);
  if (assessmentUnavailable) uncertain.push(assessmentUnavailable);
  if (probeUnavailable) uncertain.push(probeUnavailable);
  if (deploymentUnavailable) uncertain.push(deploymentUnavailable);
  if (evidence.assessments.state === "loaded") {
    observations += evidence.assessments.value.length;
    for (const item of evidence.assessments.value) {
      if (item.stale) { incomplete = true; uncertain.push(`Compatibiliteitsbeoordeling ${item.id} is verouderd.`); }
      if (!item.stale && (item.status === "incompatible" || item.status === "blocked")) {
        issues.push(`Compatibiliteitsbeoordeling ${item.id}: status=${item.status}, blockers=${item.blockers.join(", ") || "geen vermeld"}.`);
      } else if (item.status !== "compatible" || item.stale) {
        incomplete = true;
        uncertain.push(`Compatibiliteitsbeoordeling ${item.id}: status=${item.status}; de huidige compatibiliteit is onbekend.`);
      }
    }
  }
  if (evidence.probes.state === "loaded") {
    observations += evidence.probes.value.length;
    for (const item of evidence.probes.value) {
      if (item.status === "failed" || item.failure_code) {
        issues.push(`Runtimeprobe ${item.id}: status=${item.status}, failure_code=${item.failure_code ?? "niet meegegeven"}.`);
      } else if (!["ready", "completed", "cancelled"].includes(item.status)) {
        incomplete = true;
        uncertain.push(`Runtimeprobe ${item.id}: status=${item.status}; de probe heeft nog geen sluitende status bereikt.`);
      }
    }
  }
  if (evidence.deployments.state === "loaded") {
    observations += evidence.deployments.value.length;
    for (const item of evidence.deployments.value) {
      if (["unhealthy", "unavailable", "degraded"].includes(item.health_status) || item.residency.failure_code) {
        issues.push(`Uitrol ${item.id} (${item.capability}): health_status=${item.health_status}, residency_failure=${item.residency.failure_code ?? "geen"}.`);
      } else if (item.health_status !== "healthy") {
        incomplete = true;
        uncertain.push(`Uitrol ${item.id} (${item.capability}): health_status=${item.health_status}.`);
      }
    }
  }
  if (!observations) incomplete = true;
  return diagnosis("runtime", "Runtimecompatibiliteit en probes", issues, incomplete,
    issues.length ? uncertain : [`${observations} getypeerde compatibiliteits-, probe- of uitrolrecord(s) teruggegeven; geslaagde historische probes bewijzen de huidige runtimegezondheid niet.`, ...uncertain], nextAction, runbook);
}

function credentialCheck(evidence: Pick<TroubleshootingEvidence, "projects" | "secretSlots" | "gatewayRequests">): TroubleshootingCheck {
  const runbook = runbooks.credentials;
  const nextAction = "Controleer de exacte projectvereiste en het bereik van de toegangsgegevens; kopieer of log geen geheimen.";
  const issues: string[] = [];
  let incomplete = readUnknown(evidence.projects) || readUnknown(evidence.secretSlots) || readUnknown(evidence.gatewayRequests);
  const uncertain: string[] = [];
  const projectsUnavailable = readUnavailable("Gereedheid van projecttoegang", evidence.projects);
  const secretsUnavailable = readUnavailable("Metadata van geheimslots", evidence.secretSlots);
  const gatewayUnavailable = readUnavailable("Gatewayrecords voor toegangsgegevens", evidence.gatewayRequests);
  if (projectsUnavailable) uncertain.push(projectsUnavailable);
  if (secretsUnavailable) uncertain.push(secretsUnavailable);
  if (gatewayUnavailable) uncertain.push(gatewayUnavailable);
  let observations = 0;
  if (evidence.projects.state === "loaded") {
    const requirements = evidence.projects.value.flatMap((project) => project.requirements.map((requirement) => ({ project, requirement })));
    observations += requirements.length;
    for (const { project, requirement } of requirements) {
      if (!requirement.credential_ready) {
        issues.push(`Project ${project.key}, vereiste ${requirement.id} (${requirement.capability}): credential_ready=false.`);
      }
    }
  }
  if (evidence.secretSlots.state === "loaded") {
    const failedTests = evidence.secretSlots.value.slot.versions.filter((version) => version.test_status === "failed");
    observations += evidence.secretSlots.value.slot.versions.length + 1;
    for (const version of failedTests) {
      issues.push(`Geheimslot ${evidence.secretSlots.value.slot.slot}: versie ${version.version} test_status=failed.`);
    }
  }
  if (evidence.gatewayRequests.state === "loaded") {
    observations += evidence.gatewayRequests.value.length;
    for (const request of evidence.gatewayRequests.value) {
      if (request.failure_code === "CAPABILITY_NOT_AUTHORIZED") {
        issues.push(`Gatewayaanvraag ${request.request_id} (${request.capability}): failure_code=CAPABILITY_NOT_AUTHORIZED.`);
      }
    }
  }
  if (!observations) incomplete = true;
  return diagnosis("credentials", "Metadata van toegangsgegevens", issues, incomplete,
    issues.length ? uncertain : [`${observations} projectvereiste-, geheimslot- of gatewayrecord(s) teruggegeven; deze metadata is geen live test van de toegangsgegevens.`, ...uncertain], nextAction, runbook);
}

function backupCheck(recovery: EvidenceRead<RecoveryDashboard>, backups: EvidenceRead<BackupSet[]>): TroubleshootingCheck {
  const runbook = runbooks.backups;
  const nextAction = "Lees de foutcode en het verificatiebewijs van de back-up, herstel de vastgelegde oorzaak en maak en verifieer daarna een nieuwe back-up.";
  if (recovery.state === "unknown" || backups.state === "unknown") {
    return diagnosis("backups", "Back-up en herstel", [], true,
      [readSummary("Hersteldashboard", recovery, () => "Hersteldashboard geladen."),
        readSummary("Bewijs van back-upsets", backups, (value) => `${value.length} back-upset(s) geladen.`)], nextAction, runbook);
  }
  const issues: string[] = [];
  let incomplete = false;
  if (recovery.value.stale_backup) {
    issues.push(`Hersteldashboard: stale_backup=true; latest_verified_backup_id=${recovery.value.latest_verified_backup_id ?? "geen"}.`);
  }
  if (!recovery.value.latest_verified_backup_id && recovery.value.verified_backup_count === 0) {
    issues.push("Hersteldashboard: er is geen geverifieerde back-up geregistreerd.");
  } else if (!recovery.value.latest_verified_backup_id && recovery.value.verified_backup_count > 0) {
    incomplete = true;
  }
  for (const item of backups.value) {
    if (item.state === "FAILED" || item.failure_code) {
      issues.push(`Back-up ${item.backup_id} (${item.id}): state=${item.state}, failure_code=${item.failure_code ?? "niet meegegeven"}.`);
    }
  }
  return diagnosis("backups", "Back-up en herstel", issues, incomplete,
    issues.length ? (incomplete ? ["Back-upidentiteit en aantal in het hersteldashboard komen niet overeen; de huidige back-upstatus is onbekend."] : [])
      : [`${recovery.value.verified_backup_count} geverifieerde back-up(s) geregistreerd; geen mislukte back-upset in ${backups.value.length} teruggegeven record(s).`], nextAction, runbook);
}

function migrationCheck(migrations: EvidenceRead<MigrationPlan[]>, cutovers: EvidenceRead<MigrationCutoverOperation[]>): TroubleshootingCheck {
  const runbook = runbooks.migrations;
  const nextAction = "Controleer het exacte plan en het cutoverbewijs, bevestig de externe aliasstatus en volg het migratierunbook voordat je de status wijzigt.";
  if (migrations.state === "unknown" || cutovers.state === "unknown") {
    return diagnosis("migrations", "Migratieplannen en cutovers", [], true,
      [readSummary("Bewijs van migratieplannen", migrations, (value) => `${value.length} migratieplan(nen) geladen.`),
        readSummary("Cutoverbewijs", cutovers, (value) => `${value.length} cutoverrecord(s) geladen.`)], nextAction, runbook);
  }
  const issues = [
    ...migrations.value.filter((plan) => ["FAILED", "VALIDATION_FAILED", "MANUAL_INTERVENTION_REQUIRED"].includes(plan.state) || Boolean(plan.failure_code)).map((plan) =>
      `Migratieplan ${plan.id}: state=${plan.state}, failure_code=${plan.failure_code ?? "niet meegegeven"}.`),
    ...cutovers.value.filter((operation) => operation.stage === "FAILED" || Boolean(operation.failure_code)).map((operation) =>
      `Cutover ${operation.id} voor plan ${operation.migration_plan_id}: stage=${operation.stage}, failure_code=${operation.failure_code}.`),
  ];
  return diagnosis("migrations", "Migratieplannen en cutovers", issues, false,
    issues.length ? [] : [`${migrations.value.length} plan(nen) en ${cutovers.value.length} cutoverrecord(s) teruggegeven; er is geen foutcode geregistreerd.`], nextAction, runbook);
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
