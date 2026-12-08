import type { SelfCheckReport, SelfCheckResult, SelfCheckStatus } from "../lib/api";
import type { ActiveSchedulerLease, ActiveSchedulerLeaseInventory, ArtifactJob, RecoveryDashboard } from "../types";

export type OperationsCockpitRead<T> =
  | { state: "loaded"; value: T }
  | { state: "unknown"; reason: "not_loaded" | "read_failed" };

export interface OperationsCockpitEvidence {
  jobs: OperationsCockpitRead<ArtifactJob[]>;
  selfCheck: OperationsCockpitRead<SelfCheckReport>;
  recovery: OperationsCockpitRead<RecoveryDashboard>;
  activeLeases: OperationsCockpitRead<ActiveSchedulerLeaseInventory>;
}

type SignalState = "ATTENTION" | "FAIL" | "WARN" | "PASS" | "IN PROGRESS" | "STALE" | "MISSING" | "FRESH" | "UNKNOWN";
type JobSummary = { open: number; failed: number; unknownStatuses: number; fullPage: boolean };

const OPEN_JOB_STATES = new Set(["queued", "claimed", "downloading", "verifying", "promoting"]);
const KNOWN_JOB_STATES = new Set([...OPEN_JOB_STATES, "completed", "failed", "cancelled"]);

function reasonText(reason: "not_loaded" | "read_failed"): string {
  return reason === "read_failed" ? "Read failed; no state is inferred." : "Evidence has not loaded; state is unknown.";
}

function stateClass(state: string): string {
  return state.toLowerCase().replaceAll(" ", "-").replaceAll("_", "-");
}

function jobSummary(read: OperationsCockpitRead<ArtifactJob[]>): JobSummary | null {
  if (read.state === "unknown") return null;
  return {
    open: read.value.filter((job) => OPEN_JOB_STATES.has(job.status)).length,
    failed: read.value.filter((job) => job.status === "failed").length,
    unknownStatuses: read.value.filter((job) => !KNOWN_JOB_STATES.has(job.status)).length,
    fullPage: read.value.length === 100,
  };
}

function checkForKey(read: OperationsCockpitRead<SelfCheckReport>, key: SelfCheckResult["key"]): SelfCheckResult | null {
  if (read.state === "unknown" || read.value.read_only !== true) return null;
  return read.value.checks.find((check) => check.key === key) ?? null;
}

function healthState(check: SelfCheckResult | null): SignalState {
  if (!check || check.status === "unknown") return "UNKNOWN";
  return check.status.toUpperCase() as SignalState;
}

function date(value?: string | null): string {
  if (!value) return "unknown";
  const instant = new Date(value);
  return Number.isFinite(instant.getTime()) ? instant.toLocaleString() : "unknown";
}

function backupSummary(read: OperationsCockpitRead<RecoveryDashboard>): { state: SignalState; text: string; issue: boolean; unknown: boolean } {
  if (read.state === "unknown") return { state: "UNKNOWN", text: reasonText(read.reason), issue: false, unknown: true };
  const report = read.value;
  const failed = report.backup_states.FAILED ?? 0;
  if (report.verified_backup_count === 0 || !report.latest_verified_backup_id) {
    return { state: "MISSING", text: `No verified backup is recorded. ${failed} failed backup set(s).`, issue: true, unknown: false };
  }
  const age = report.latest_verified_backup_age_seconds;
  if (age == null || !Number.isFinite(age) || age < 0) {
    return { state: "UNKNOWN", text: "Latest verified backup age is unavailable.", issue: failed > 0, unknown: true };
  }
  if (report.stale_backup) {
    return { state: "STALE", text: `Latest verified backup is ${Math.round(age / 3600)} hour(s) old; ${failed} failed backup set(s).`, issue: true, unknown: false };
  }
  if (failed > 0) {
    return { state: "ATTENTION", text: `${failed} failed backup set(s); latest verified backup is ${Math.round(age / 3600)} hour(s) old.`, issue: true, unknown: false };
  }
  return { state: "FRESH", text: `Latest verified backup is ${Math.round(age / 3600)} hour(s) old; observed ${date(report.observed_at)}.`, issue: false, unknown: false };
}

function selfCheckDescription(read: OperationsCockpitRead<SelfCheckReport>, check: SelfCheckResult | null): string {
  if (read.state === "unknown") return reasonText(read.reason);
  if (read.value.read_only !== true) return "Self Check did not confirm read-only operation; current health is unknown.";
  if (!check) return "This check was absent; current health is unknown.";
  return `${check.summary} Observed ${date(read.value.observed_at)}.`;
}

function leaseIdentityUnknown(lease: ActiveSchedulerLease): boolean {
  return !lease.project_id || !lease.node_id || lease.workload_status === "UNKNOWN";
}

function ActiveLeaseCard({ read }: { read: OperationsCockpitRead<ActiveSchedulerLeaseInventory> }) {
  if (read.state === "unknown") {
    return <SignalCard title="Active lease records" state="UNKNOWN" description={reasonText(read.reason)} />;
  }
  const { value } = read;
  const unknown = value.completeness !== "COMPLETE" || value.leases.some(leaseIdentityUnknown);
  const state: SignalState = unknown ? "UNKNOWN" : value.leases.length ? "IN PROGRESS" : "PASS";
  const description = value.completeness === "TRUNCATED"
    ? `Showing ${value.returned_count} lease records; the bounded ${value.limit}-record inventory is truncated.`
    : value.leases.length === 0
      ? `No current scheduler lease records were returned at ${date(value.observed_at)}.`
      : `${value.returned_count} current scheduler lease record(s) observed ${date(value.observed_at)}.${unknown ? " One or more workload or project/node identities are UNKNOWN." : ""}`;
  return <article className="panel operation-card active-leases-card" aria-label="Active lease records">
    <div><span className="eyebrow">Active lease records</span><span className={`status-chip ${stateClass(state)}`}>{state}</span></div>
    <p>{description}</p>
    {value.leases.length ? <div className="active-lease-records">
      {value.leases.map((lease) => <section className="active-lease-record" key={lease.lease_id}>
        <div><strong>{lease.lease_state}</strong><span>{lease.workload_status}</span><span>{lease.priority}</span></div>
        <dl>
          <dt>Project</dt><dd><code>{lease.project_id ?? "UNKNOWN"}</code></dd>
          <dt>Node</dt><dd><code>{lease.node_id ?? "UNKNOWN"}</code></dd>
          <dt>Deployment</dt><dd><code>{lease.deployment_id}</code></dd>
          <dt>Accelerator</dt><dd><code>{lease.accelerator_id}</code></dd>
          <dt>Lease ID</dt><dd><code>{lease.lease_id}</code></dd>
          <dt>Heartbeat</dt><dd>{date(lease.heartbeat_at)}</dd>
          <dt>Expires</dt><dd>{date(lease.expires_at)}</dd>
        </dl>
      </section>)}
    </div> : null}
    <small>Read from persisted scheduler lease state. Heartbeat time is shown as recorded; it is not a live node check. This record does not confirm physical GPU residency.</small>
  </article>;
}

export function OperationsCockpit({ evidence }: { evidence: OperationsCockpitEvidence }) {
  const jobs = jobSummary(evidence.jobs);
  const nodes = checkForKey(evidence.selfCheck, "nodes");
  const scheduler = checkForKey(evidence.selfCheck, "scheduler");
  const storage = checkForKey(evidence.selfCheck, "storage");
  const backup = backupSummary(evidence.recovery);
  const leaseInventoryUnknown = evidence.activeLeases.state === "unknown"
    || evidence.activeLeases.value.completeness !== "COMPLETE"
    || evidence.activeLeases.value.leases.some(leaseIdentityUnknown);

  const knownIssues: string[] = [];
  const unknowns: string[] = [];
  if (leaseInventoryUnknown) unknowns.push("Active lease inventory");
  if (!jobs) unknowns.push("Artifact jobs");
  else {
    if (jobs.failed > 0) knownIssues.push(`${jobs.failed} failed artifact job(s)`);
    if (jobs.fullPage) unknowns.push("Artifact job list may be truncated at 100 records");
    if (jobs.unknownStatuses > 0) unknowns.push(`${jobs.unknownStatuses} unrecognized artifact job status(es)`);
  }
  if (backup.issue) knownIssues.push("Backup evidence needs attention");
  if (backup.unknown) unknowns.push("Backup freshness");
  for (const [label, check] of [["Nodes", nodes], ["Scheduler", scheduler], ["Storage", storage]] as const) {
    const status = healthState(check);
    if (status === "FAIL" || status === "WARN") knownIssues.push(`${label.toLowerCase()} self-check is ${status.toLowerCase()}`);
    if (status === "UNKNOWN") unknowns.push(`${label.toLowerCase()} health`);
  }
  if (evidence.selfCheck.state === "unknown") unknowns.push("Self Check");
  else if (evidence.selfCheck.value.read_only !== true) unknowns.push("Self Check read-only confirmation");

  const hasActiveLeases = evidence.activeLeases.state === "loaded" && evidence.activeLeases.value.leases.length > 0;
  const overall: SignalState = knownIssues.length ? "ATTENTION" : unknowns.length ? "UNKNOWN" : jobs?.open || hasActiveLeases ? "IN PROGRESS" : "PASS";
  const summary = knownIssues.length
    ? `${knownIssues.length} known attention item(s); ${unknowns.length} signal(s) remain unknown.`
    : `${unknowns.length} signal(s) remain unknown; no complete all-clear is inferred.`;

  const jobText = evidence.jobs.state === "unknown"
    ? reasonText(evidence.jobs.reason)
    : `${jobs?.open ?? 0} open · ${jobs?.failed ?? 0} failed in ${evidence.jobs.value.length} returned artifact job(s).${jobs?.fullPage ? " Counts cover the newest 100 only; more jobs may exist." : ""}${jobs?.unknownStatuses ? ` ${jobs.unknownStatuses} unrecognized status(es).` : ""}`;
  return <section className="operations-stack" aria-labelledby="operations-cockpit-title">
    <div className="operations-section-title">
      <div><span className="eyebrow">READ-ONLY ATTENTION SUMMARY</span><h2 id="operations-cockpit-title">Operations attention</h2></div>
    </div>
    <div className="operations-summary" aria-label="Operations attention summary">
      <article className="panel" aria-label="Overall operations status">
        <span className={`status-chip ${stateClass(overall)}`}>COCKPIT · {overall}</span>
        <h3>{knownIssues.length} known attention item(s)</h3>
        <p>{summary}</p>
      </article>
      <SignalCard title="Artifact jobs" state={evidence.jobs.state === "unknown" ? "UNKNOWN" : jobs?.failed ? "ATTENTION" : jobs?.fullPage || jobs?.unknownStatuses ? "UNKNOWN" : jobs?.open ? "IN PROGRESS" : "PASS"} description={jobText} />
      <ActiveLeaseCard read={evidence.activeLeases} />
      <SignalCard title="Backup freshness" state={backup.state} description={backup.text} />
    </div>
    <div className="operations-grid" aria-label="Infrastructure health checks">
      <SignalCard title="Node health" state={healthState(nodes)} description={selfCheckDescription(evidence.selfCheck, nodes)} />
      <SignalCard title="Scheduler health" state={healthState(scheduler)} description={selfCheckDescription(evidence.selfCheck, scheduler)} />
      <SignalCard title="Storage health" state={healthState(storage)} description={selfCheckDescription(evidence.selfCheck, storage)} />
    </div>
    <p className="eyebrow">Node, scheduler, and storage states come from the latest passive read-only Self Check. Its scheduler result checks inputs and policy; it does not prove placement. Lease records show current persisted reservations at their observation time and do not confirm physical GPU residency.</p>
  </section>;
}

function SignalCard({ title, state, description }: { title: string; state: SignalState; description: string }) {
  return <article className="panel operation-card" aria-label={title}>
    <div><span className="eyebrow">{title}</span><span className={`status-chip ${stateClass(state)}`}>{state}</span></div>
    <p>{description}</p>
  </article>;
}
