import type { SelfCheckReport, SelfCheckResult, SelfCheckStatus } from "../lib/api";
import type { ActiveSchedulerLease, ActiveSchedulerLeaseInventory, ArtifactJob, RecoveryDashboard } from "../types";
import { formatDateTime } from "../lib/format";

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

const SIGNAL_LABELS: Record<SignalState, string> = {
  ATTENTION: "Aandacht nodig", FAIL: "Mislukt", WARN: "Waarschuwing", PASS: "In orde", "IN PROGRESS": "Bezig",
  STALE: "Verouderd", MISSING: "Ontbreekt", FRESH: "Actueel", UNKNOWN: "Onbekend",
};
const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;

const OPEN_JOB_STATES = new Set(["queued", "claimed", "downloading", "verifying", "promoting"]);
const KNOWN_JOB_STATES = new Set([...OPEN_JOB_STATES, "completed", "failed", "cancelled"]);

function reasonText(reason: "not_loaded" | "read_failed"): string {
  return reason === "read_failed" ? "Lezen mislukt; er wordt geen status afgeleid." : "Het bewijs is niet geladen; de status is onbekend.";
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
  if (!value) return "onbekend";
  const instant = new Date(value);
  return Number.isFinite(instant.getTime()) ? formatDateTime(instant) : "onbekend";
}

function backupSummary(read: OperationsCockpitRead<RecoveryDashboard>): { state: SignalState; text: string; issue: boolean; unknown: boolean } {
  if (read.state === "unknown") return { state: "UNKNOWN", text: reasonText(read.reason), issue: false, unknown: true };
  const report = read.value;
  const failed = report.backup_states.FAILED ?? 0;
  if (report.verified_backup_count === 0 || !report.latest_verified_backup_id) {
    return { state: "MISSING", text: `Er is geen geverifieerde back-up geregistreerd. ${plural(failed, "mislukte back-upset", "mislukte back-upsets")}.`, issue: true, unknown: false };
  }
  const age = report.latest_verified_backup_age_seconds;
  if (age == null || !Number.isFinite(age) || age < 0) {
    return { state: "UNKNOWN", text: "De leeftijd van de laatste geverifieerde back-up is niet beschikbaar.", issue: failed > 0, unknown: true };
  }
  if (report.stale_backup) {
    return { state: "STALE", text: `De laatste geverifieerde back-up is ${Math.round(age / 3600)} uur oud; ${plural(failed, "mislukte back-upset", "mislukte back-upsets")}.`, issue: true, unknown: false };
  }
  if (failed > 0) {
    return { state: "ATTENTION", text: `${plural(failed, "mislukte back-upset", "mislukte back-upsets")}; de laatste geverifieerde back-up is ${Math.round(age / 3600)} uur oud.`, issue: true, unknown: false };
  }
  return { state: "FRESH", text: `De laatste geverifieerde back-up is ${Math.round(age / 3600)} uur oud; waargenomen op ${date(report.observed_at)}.`, issue: false, unknown: false };
}

function selfCheckDescription(read: OperationsCockpitRead<SelfCheckReport>, check: SelfCheckResult | null): string {
  if (read.state === "unknown") return reasonText(read.reason);
  if (read.value.read_only !== true) return "De zelftest bevestigde niet dat er alleen werd gelezen; de huidige gezondheid is onbekend.";
  if (!check) return "Deze controle ontbrak; de huidige gezondheid is onbekend.";
  return `${check.summary} Waargenomen op ${date(read.value.observed_at)}.`;
}

function leaseIdentityUnknown(lease: ActiveSchedulerLease): boolean {
  return !lease.project_id || !lease.node_id || lease.workload_status === "UNKNOWN";
}

function ActiveLeaseCard({ read }: { read: OperationsCockpitRead<ActiveSchedulerLeaseInventory> }) {
  if (read.state === "unknown") {
    return <SignalCard title="Actieve leaserecords" state="UNKNOWN" description={reasonText(read.reason)} />;
  }
  const { value } = read;
  const unknown = value.completeness !== "COMPLETE" || value.leases.some(leaseIdentityUnknown);
  const state: SignalState = unknown ? "UNKNOWN" : value.leases.length ? "IN PROGRESS" : "PASS";
  const description = value.completeness === "TRUNCATED"
    ? `${value.returned_count} leaserecords getoond; de begrensde inventaris van ${value.limit} records is ingekort.`
    : value.leases.length === 0
      ? `Op ${date(value.observed_at)} zijn geen actuele scheduler-leaserecords teruggegeven.`
      : `${plural(value.returned_count, "actueel scheduler-leaserecord", "actuele scheduler-leaserecords")} waargenomen op ${date(value.observed_at)}.${unknown ? " Een of meer workload- of project-/node-identiteiten zijn Onbekend." : ""}`;
  return <article className="panel operation-card active-leases-card" aria-label="Actieve leaserecords">
    <div><span className="eyebrow">Actieve leaserecords</span><span className={`status-chip ${stateClass(state)}`}>{SIGNAL_LABELS[state]}</span></div>
    <p>{description}</p>
    {value.leases.length ? <div className="active-lease-records">
      {value.leases.map((lease) => <section className="active-lease-record" key={lease.lease_id}>
        <div><strong>{lease.lease_state}</strong><span>{lease.workload_status}</span><span>{lease.priority}</span></div>
        <dl>
          <dt>Project</dt><dd><code>{lease.project_id ?? "Onbekend"}</code></dd>
          <dt>Rekennode</dt><dd><code>{lease.node_id ?? "Onbekend"}</code></dd>
          <dt>Uitrol</dt><dd><code>{lease.deployment_id}</code></dd>
          <dt>Versneller</dt><dd><code>{lease.accelerator_id}</code></dd>
          <dt>Lease-ID</dt><dd><code>{lease.lease_id}</code></dd>
          <dt>Heartbeat</dt><dd>{date(lease.heartbeat_at)}</dd>
          <dt>Verloopt</dt><dd>{date(lease.expires_at)}</dd>
        </dl>
      </section>)}
    </div> : null}
    <small>Gelezen uit de opgeslagen leasestatus van de scheduler. De heartbeat-tijd wordt getoond zoals geregistreerd; het is geen live controle van de rekennode. Dit record bevestigt geen fysieke GPU-residentie.</small>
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
  if (leaseInventoryUnknown) unknowns.push("Inventaris van actieve leases");
  if (!jobs) unknowns.push("Artifacttaken");
  else {
    if (jobs.failed > 0) knownIssues.push(plural(jobs.failed, "mislukte artifacttaak", "mislukte artifacttaken"));
    if (jobs.fullPage) unknowns.push("De lijst met artifacttaken is mogelijk ingekort op 100 records");
    if (jobs.unknownStatuses > 0) unknowns.push(plural(jobs.unknownStatuses, "onbekende status van artifacttaken", "onbekende statussen van artifacttaken"));
  }
  if (backup.issue) knownIssues.push("Back-upbewijs vraagt aandacht");
  if (backup.unknown) unknowns.push("Actualiteit van back-ups");
  for (const [label, check] of [["rekennodes", nodes], ["scheduler", scheduler], ["opslag", storage]] as const) {
    const status = healthState(check);
    if (status === "FAIL" || status === "WARN") knownIssues.push(`zelftest ${label} is ${status === "FAIL" ? "mislukt" : "waarschuwing"}`);
    if (status === "UNKNOWN") unknowns.push(`gezondheid van ${label}`);
  }
  if (evidence.selfCheck.state === "unknown") unknowns.push("Zelftest");
  else if (evidence.selfCheck.value.read_only !== true) unknowns.push("Bevestiging dat de zelftest alleen leest");

  const hasActiveLeases = evidence.activeLeases.state === "loaded" && evidence.activeLeases.value.leases.length > 0;
  const overall: SignalState = knownIssues.length ? "ATTENTION" : unknowns.length ? "UNKNOWN" : jobs?.open || hasActiveLeases ? "IN PROGRESS" : "PASS";
  const summary = knownIssues.length
    ? `${plural(knownIssues.length, "bekend aandachtspunt", "bekende aandachtspunten")}; ${plural(unknowns.length, "signaal blijft", "signalen blijven")} onbekend.`
    : `${plural(unknowns.length, "signaal blijft", "signalen blijven")} onbekend; er wordt geen volledige alles-in-orde afgeleid.`;

  const jobText = evidence.jobs.state === "unknown"
    ? reasonText(evidence.jobs.reason)
    : `${jobs?.open ?? 0} open · ${jobs?.failed ?? 0} mislukt in ${plural(evidence.jobs.value.length, "teruggegeven artifacttaak", "teruggegeven artifacttaken")}.${jobs?.fullPage ? " De aantallen betreffen enkel de nieuwste 100; er kunnen meer taken zijn." : ""}${jobs?.unknownStatuses ? ` ${plural(jobs.unknownStatuses, "onbekende status", "onbekende statussen")}.` : ""}`;
  return <section className="operations-stack" aria-labelledby="operations-cockpit-title">
    <div className="operations-section-title">
      <div><span className="eyebrow">Aandachtsoverzicht (alleen lezen)</span><h2 id="operations-cockpit-title">Aandacht voor operaties</h2></div>
    </div>
    <div className="operations-summary" aria-label="Samenvatting aandacht voor operaties">
      <article className="panel" aria-label="Algemene operationele status">
        <span className={`status-chip ${stateClass(overall)}`}>Cockpit · {SIGNAL_LABELS[overall]}</span>
        <h3>{plural(knownIssues.length, "bekend aandachtspunt", "bekende aandachtspunten")}</h3>
        <p>{summary}</p>
      </article>
      <SignalCard title="Artifacttaken" state={evidence.jobs.state === "unknown" ? "UNKNOWN" : jobs?.failed ? "ATTENTION" : jobs?.fullPage || jobs?.unknownStatuses ? "UNKNOWN" : jobs?.open ? "IN PROGRESS" : "PASS"} description={jobText} />
      <ActiveLeaseCard read={evidence.activeLeases} />
      <SignalCard title="Actualiteit van back-ups" state={backup.state} description={backup.text} />
    </div>
    <div className="operations-grid" aria-label="Gezondheidscontroles van de infrastructuur">
      <SignalCard title="Gezondheid rekennodes" state={healthState(nodes)} description={selfCheckDescription(evidence.selfCheck, nodes)} />
      <SignalCard title="Gezondheid scheduler" state={healthState(scheduler)} description={selfCheckDescription(evidence.selfCheck, scheduler)} />
      <SignalCard title="Gezondheid opslag" state={healthState(storage)} description={selfCheckDescription(evidence.selfCheck, storage)} />
    </div>
    <p className="eyebrow">De status van rekennodes, scheduler en opslag komt uit de laatste passieve zelftest (alleen lezen). Het schedulerresultaat controleert invoer en beleid; het bewijst geen plaatsing. Leaserecords tonen de huidige opgeslagen reserveringen op het moment van waarneming en bevestigen geen fysieke GPU-residentie.</p>
  </section>;
}

function SignalCard({ title, state, description }: { title: string; state: SignalState; description: string }) {
  return <article className="panel operation-card" aria-label={title}>
    <div><span className="eyebrow">{title}</span><span className={`status-chip ${stateClass(state)}`}>{SIGNAL_LABELS[state]}</span></div>
    <p>{description}</p>
  </article>;
}
