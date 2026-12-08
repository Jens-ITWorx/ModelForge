import { useEffect, useState } from "react";
import { Archive, CheckCircle2, Clock3, DatabaseBackup, FileCheck2, HardDriveDownload, History, LockKeyhole, RefreshCw, ShieldAlert } from "lucide-react";

import { api, operatorCredentialReference } from "../lib/api";
import { TabList, TabPanel } from "./TabList";
import type { ArtifactRecovery, BackupCapacityEstimate, BackupSet, RecoveryAsset, RecoveryDashboard, RecoveryPolicy, RecoveryRetentionPreview, RestoreOperation, RestorePlan } from "../types";

type Tab = "readiness" | "backups" | "verification" | "plans" | "restores" | "artifacts" | "policies" | "assets" | "history";
const tabs: Array<{ key: Tab; label: string }> = [
  { key: "readiness", label: "Recovery readiness" }, { key: "backups", label: "Backup sets" },
  { key: "verification", label: "Verification" }, { key: "plans", label: "Restore plans" },
  { key: "restores", label: "Restores" }, { key: "artifacts", label: "Artifact recovery" },
  { key: "policies", label: "Policies" }, { key: "assets", label: "Assets" },
  { key: "history", label: "History" },
];

interface RecoveryData {
  dashboard: RecoveryDashboard | null; policies: RecoveryPolicy[]; assets: RecoveryAsset[];
  backups: BackupSet[]; plans: RestorePlan[]; restores: RestoreOperation[];
  artifacts: ArtifactRecovery[]; capacity: BackupCapacityEstimate | null;
}
const empty: RecoveryData = { dashboard: null, policies: [], assets: [], backups: [], plans: [], restores: [], artifacts: [], capacity: null };

function date(value?: string | null): string { return value ? new Date(value).toLocaleString() : "—"; }
function bytes(value?: number | null): string { return value == null ? "unknown" : `${(value / 1024 ** 3).toFixed(2)} GiB`; }
function seconds(value?: number | null): string { return value == null ? "not measured" : `${value.toFixed(2)} s`; }
function duration(value?: number | null): string {
  if (value == null) return "not measured";
  if (value < 90) return `${value.toFixed(1)} s`;
  return `${(value / 3600).toFixed(1)} h`;
}
function stateClass(value: string): string { return value.toLowerCase().replaceAll("_", "-"); }
function digest(value?: string | null): string { return value ? `${value.slice(0, 12)}…` : "—"; }

export function RecoveryWorkspace({ targetBackupId }: { targetBackupId?: string | null } = {}) {
  const sessionCredential = operatorCredentialReference();
  const [tab, setTab] = useState<Tab>(targetBackupId ? "backups" : "readiness");
  const [token, setToken] = useState(sessionCredential); const [data, setData] = useState<RecoveryData>(empty);
  const [loading, setLoading] = useState(false); const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [refreshGeneration, setRefreshGeneration] = useState(0);

  useEffect(() => { setTab(targetBackupId ? "backups" : "readiness"); }, [targetBackupId]);

  async function refresh() {
    if (!token) return; setRefreshGeneration((current) => current + 1); setLoading(true); setError(null);
    try {
      const [dashboard, policies, assets, backups, plans, restores, artifacts, capacity] = await Promise.all([
        api.recoveryDashboard(token), api.recoveryPolicies(token), api.recoveryAssets(token),
        api.backupSets(token), api.restorePlans(token), api.restoreOperations(token),
        api.artifactRecoveries(token), api.recoveryCapacity(token),
      ]);
      setData({ dashboard, policies, assets, backups, plans, restores, artifacts, capacity });
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Recovery state unavailable"); }
    finally { setLoading(false); }
  }
  async function run(action: () => Promise<unknown>, message: string, refreshAfter = true) {
    setError(null); setNotice(null);
    try { await action(); setNotice(message); if (refreshAfter) await refresh(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Recovery action failed"); }
  }
  useEffect(() => { if (sessionCredential) void refresh(); }, [sessionCredential]);

  return <div className="operations-stack">
    {!sessionCredential ? <form className="panel operations-boundary" onSubmit={(event) => { event.preventDefault(); void refresh(); }}><LockKeyhole size={25} /><div><span className="eyebrow">M15 · RECOVERY TRUTH</span><h2>Verified backups, restore plans and measured recovery</h2><p>Every figure here is measured. A backup counts only once its manifest and payload hashes verify, and a restore is READY only after its restored state has been compared with the state that was backed up.</p></div><label htmlFor="recovery-operator-key">Operator API key</label><input id="recovery-operator-key" name="operator-api-key" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" /><button type="submit" disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Loading…" : "Load recovery"}</button></form> : null}
    {error ? <div className="error-banner"><strong>Recovery view unavailable</strong><span>{error}. No protected state is inferred.</span></div> : null}
    {notice ? <div className="lifecycle-notice"><CheckCircle2 size={16} />{notice}</div> : null}
    <TabList idPrefix="recovery" label="Recovery views" className="lifecycle-tabs operations-tabs" tabs={tabs} active={tab} onSelect={setTab} />
    <TabPanel idPrefix="recovery" active={tab}>
      {tab === "readiness" ? <Readiness data={data} token={token} error={error} refreshGeneration={refreshGeneration} run={run} /> : null}
      {tab === "backups" ? <Backups backups={data.backups} capacity={data.capacity} token={token} run={run} targetBackupId={targetBackupId} /> : null}
      {tab === "verification" ? <Verification backups={data.backups} /> : null}
      {tab === "plans" ? <Plans plans={data.plans} token={token} run={run} /> : null}
      {tab === "restores" ? <Restores restores={data.restores} /> : null}
      {tab === "artifacts" ? <Artifacts artifacts={data.artifacts} /> : null}
      {tab === "policies" ? <Policies policies={data.policies} /> : null}
      {tab === "assets" ? <Assets assets={data.assets} /> : null}
      {tab === "history" ? <HistoryView backups={data.backups} restores={data.restores} /> : null}
    </TabPanel>
  </div>;
}

function Readiness({ data, token, error, refreshGeneration, run }: { data: RecoveryData; token: string; error: string | null; refreshGeneration: number; run: (action: () => Promise<unknown>, message: string, refreshAfter?: boolean) => Promise<void> }) {
  const [retentionPreviewState, setRetentionPreviewState] = useState<{ token: string; value: RecoveryRetentionPreview } | null>(null);
  const retentionPreview = retentionPreviewState?.token === token && !error ? retentionPreviewState.value : null;
  useEffect(() => { setRetentionPreviewState(null); }, [token, error, refreshGeneration]);
  const current = data.dashboard;
  if (!current) return <Empty text="No recovery state has been loaded. Supply an operator credential to read measured recovery truth." />;
  return <><section className="operations-summary">
    <article className="panel"><DatabaseBackup /><span className="eyebrow">LATEST VERIFIED BACKUP</span><h3>{current.latest_verified_backup_id ?? "NONE"}</h3><p>{current.latest_verified_backup_id ? `Verified ${date(current.latest_verified_backup_at)}` : "Authoritative state is currently unprotected."}</p></article>
    <article className="panel"><Clock3 /><span className="eyebrow">BACKUP AGE</span><h3>{current.latest_verified_backup_age_seconds == null ? "—" : duration(current.latest_verified_backup_age_seconds)}</h3><p>{current.stale_backup ? `Stale against a ${(current.backup_staleness_threshold_seconds / 3600).toFixed(1)} h policy window` : "Within the recovery policy window"}</p></article>
    <article className="panel"><FileCheck2 /><span className="eyebrow">SCHEMA REVISION</span><h3>{current.latest_verified_schema_revision ?? "—"}</h3><p>Point-in-time recovery: {current.point_in_time_support}</p></article>
    <article className="panel"><HardDriveDownload /><span className="eyebrow">OBSERVED RTO / RPO</span><h3>{seconds(current.observed_restore_seconds)}</h3><p>Data loss {seconds(current.observed_rpo_seconds)} · last rehearsal {date(current.last_restore_rehearsal_at)} ({current.last_restore_rehearsal_state ?? "none"})</p></article>
  </section>
  <section className="operations-section-title"><div><span className="eyebrow">COVERAGE</span><h2>{(current.coverage_ratio * 100).toFixed(0)}% of classified assets are protected, rehydratable or externally owned</h2><p>{current.unprotected_assets.length ? `Unprotected: ${current.unprotected_assets.join(", ")}` : "No classified asset is unprotected."} Protected {bytes(current.estimated_protected_bytes)} copied · {bytes(current.estimated_rehydratable_bytes)} rehydratable by manifest.</p></div><div className="recovery-retention-actions"><button disabled={!token} onClick={() => run(async () => { setRetentionPreviewState({ token, value: await api.recoveryRetentionPreview(token) }); }, "Read-only retention preview loaded.", false)}><RefreshCw size={15} />Preview retention</button><button disabled={!token || !retentionPreview || retentionPreview.active_restore_in_progress || retentionPreview.expiring_backup_ids.length === 0} onClick={() => run(async () => { await api.applyRecoveryRetention(token); setRetentionPreviewState(null); }, "Retention ran; the last verified backup is always preserved.")}><Archive size={15} />Apply retention</button></div></section>
  {retentionPreview ? <section className="panel recovery-retention-preview" aria-label="Retention preview">
    <div><span className="eyebrow">READ-ONLY PREVIEW · {retentionPreview.policy_key} · REV {retentionPreview.policy_revision}</span><h3>Retention decisions as of {date(retentionPreview.observed_at)}</h3><p>Keeps at least {retentionPreview.minimum_verified_backups} verified backups. Applying retention recalculates current records and policy, so its result may differ if either changes.</p>{retentionPreview.active_restore_in_progress ? <p className="failure">A restore is in progress. Retention is blocked and no backup would expire.</p> : null}</div>
    <div className="recovery-retention-lists">
      <article><h4>Would be retained ({retentionPreview.retained_backup_ids.length})</h4>{retentionPreview.retained_backup_ids.length ? <ul>{retentionPreview.decisions.filter((item) => item.decision === "RETAIN").map((item) => <li key={item.backup_id}><code>{item.backup_id}</code><span>{item.current_state.replaceAll("_", " ")} · {item.reason.replaceAll("_", " ").toLowerCase()}</span></li>)}</ul> : <p>No backup in the current retention set would be retained.</p>}</article>
      <article><h4>Would be expired ({retentionPreview.expiring_backup_ids.length})</h4>{retentionPreview.expiring_backup_ids.length ? <ul>{retentionPreview.decisions.filter((item) => item.decision === "EXPIRE").map((item) => <li key={item.backup_id}><code>{item.backup_id}</code><span>{item.current_state.replaceAll("_", " ")} · expires {date(item.expires_at)}</span></li>)}</ul> : <p>No backup currently qualifies for expiry.</p>}</article>
    </div>
  </section> : null}
  <div className="operations-grid">{current.readiness.map((item) => <article className="panel operation-card" key={item.asset_key}><div><span className="eyebrow">{item.asset_class}</span><span className={`status-chip ${stateClass(item.readiness)}`}>{item.readiness.replaceAll("_", " ")}</span></div><h3>{item.asset_name}</h3><p>{item.detail}</p><dl><dt>Policy</dt><dd>{item.policy_key}</dd><dt>RPO target</dt><dd>{item.rpo_seconds == null ? "not applicable" : duration(item.rpo_seconds)}</dd></dl></article>)}</div></>;
}

function Backups({ backups, capacity, token, run, targetBackupId }: { backups: BackupSet[]; capacity: BackupCapacityEstimate | null; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void>; targetBackupId?: string | null }) {
  const [backupId, setBackupId] = useState("");
  const selectedBackup = targetBackupId ? backups.find((item) => item.id === targetBackupId) : undefined;
  return <section>
    <div className="operations-section-title"><div><span className="eyebrow">IMMUTABLE SNAPSHOTS</span><h2>Backup sets and destination capacity</h2>{capacity ? <p>{capacity.detail}. {bytes(capacity.bytes_to_copy)} to copy, {bytes(capacity.bytes_manifest_only)} protected by manifest only.</p> : <p>Capacity has not been read yet.</p>}</div>
      <label>New backup identity<input value={backupId} onChange={(event) => setBackupId(event.target.value)} placeholder="m15-nightly-0001" /></label>
      <button disabled={!token || backupId.length < 7} onClick={() => run(() => api.createBackupSet({ backup_id: backupId, reason: "Operator-initiated backup from the Recovery workspace" }, token), "A backup set was created; verify it before it becomes restore eligible.")}><DatabaseBackup size={15} />Create backup</button></div>
    {capacity && !capacity.sufficient ? <div className="error-banner"><strong>Insufficient destination capacity</strong><span>{capacity.detail}. The backup will be refused rather than filling the disk.</span></div> : null}
    {targetBackupId && !selectedBackup ? <p role="status">Backup set {targetBackupId} was not found in the loaded bounded backup index. No other backup was selected.</p> : null}
    <div className="operations-grid">{backups.length ? backups.map((item) => <article className="panel operation-card" key={item.id} aria-label={`Backup set ${item.id}`}>
      {item.id === targetBackupId ? <span className="eyebrow">QUICK JUMP TARGET</span> : null}
      <div><span className="eyebrow">{item.policy_key} · REV {item.policy_revision}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.backup_id}</h3><p>{item.restore_eligible ? "Restore eligible" : "Not restore eligible"}{item.milestone ? ` · milestone ${item.milestone}` : ""}{item.legal_hold ? " · legal hold" : ""}</p><dl><dt>Schema</dt><dd>{item.schema_revision ?? "unknown"}</dd><dt>Payload</dt><dd>{bytes(item.payload_bytes)}</dd><dt>Encryption</dt><dd>{item.encrypted ? `${item.encryption_algorithm} · ${item.encryption_key_id}` : "not encrypted"}</dd><dt>Manifest</dt><dd>{digest(item.manifest_sha256)}</dd><dt>Verified</dt><dd>{date(item.verified_at)}</dd><dt>Expires</dt><dd>{date(item.expires_at)}</dd></dl>{item.failure_code ? <p className="failure">{item.failure_code}: {item.failure_reason}</p> : null}{item.state === "CREATED" || item.state === "FAILED" ? <button disabled={!token} onClick={() => run(() => api.verifyBackupSet(item.id, token), `Backup ${item.backup_id} was re-verified against its manifest.`)}>Verify</button> : null}</article>) : <Empty text="No backup sets exist. Authoritative control-plane state is unprotected until a verified backup exists." />}</div>
  </section>;
}

function Verification({ backups }: { backups: BackupSet[] }) {
  return <div className="operations-grid">{backups.length ? backups.map((item) => {
    const verification = (item.verification_details?.verification ?? {}) as Record<string, unknown>;
    const checks = (verification.checks ?? {}) as Record<string, string>;
    return <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.encrypted ? "ENCRYPTED" : "PLAINTEXT"}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.backup_id}</h3>{Object.keys(checks).length ? <dl>{Object.entries(checks).map(([name, value]) => <div key={name}><dt>{name.replaceAll("_", " ")}</dt><dd>{value}</dd></div>)}</dl> : <p>This backup has not been verified yet.</p>}{item.failure_code ? <p className="failure">{item.failure_code}: {item.failure_reason}</p> : null}<small>{item.entries.length} manifest object{item.entries.length === 1 ? "" : "s"}</small></article>;
  }) : <Empty text="No verification evidence exists yet." />}</div>;
}

function Plans({ plans, token, run }: { plans: RestorePlan[]; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void> }) {
  return <div className="operations-grid">{plans.length ? plans.map((item) => {
    const preflight = item.preflight as { status?: string; checks?: Array<{ check: string; status: string; detail: string }>; failure_codes?: string[] };
    return <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.mode} · {item.target_environment}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state.replaceAll("_", " ")}</span></div><h3>{item.target_label}</h3><p>{item.backup_id} → {item.database_destination_redacted}</p><dl><dt>Artifacts</dt><dd>{item.artifact_strategy}</dd><dt>Secrets</dt><dd>{item.secret_strategy}</dd><dt>Nodes</dt><dd>{item.node_strategy}</dd></dl>{preflight.checks?.length ? <dl>{preflight.checks.map((check) => <div key={check.check}><dt>{check.check.replaceAll("_", " ")}</dt><dd>{check.status} · {check.detail}</dd></div>)}</dl> : <p>No preflight has run for this plan.</p>}{preflight.failure_codes?.length ? <p className="failure">{preflight.failure_codes.join(", ")}</p> : null}<button disabled={!token} onClick={() => run(() => api.restorePlanPreflight(item.id, token), "Restore preflight completed; a restore may only start once it passes.")}>Run preflight</button></article>;
  }) : <Empty text="No restore plans exist. A restore may never target the database this control plane runs on." />}</div>;
}

function Restores({ restores }: { restores: RestoreOperation[] }) {
  return <div className="operations-grid">{restores.length ? restores.map((item) => {
    const validation = item.validation_result as { table_count?: number; fingerprint_identical?: boolean; differing_groups?: string[]; observed_rpo_seconds?: number | null };
    const diff = item.fingerprint_diff as { identical?: boolean; identical_table_count?: number; differences?: unknown[] };
    return <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.mode} · ATTEMPT {item.attempt}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state.replaceAll("_", " ")}</span></div><h3>{item.backup_id}</h3><dl><dt>Measured RTO</dt><dd>{seconds(item.rto_seconds)}</dd><dt>Measured RPO</dt><dd>{seconds(item.rpo_seconds)}</dd><dt>Restored tables</dt><dd>{validation.table_count ?? "—"}</dd><dt>Semantic fingerprint</dt><dd>{diff.identical ? "identical to the backup point" : `${diff.identical_table_count ?? 0} identical · ${(diff.differences ?? []).length} differing`}</dd><dt>Differing subjects</dt><dd>{validation.differing_groups?.length ? validation.differing_groups.join(", ") : "none"}</dd></dl>{Object.keys(item.phase_durations).length ? <dl>{Object.entries(item.phase_durations).map(([phase, value]) => <div key={phase}><dt>{phase.replaceAll("_", " ").toLowerCase()}</dt><dd>{value.toFixed(2)} s</dd></div>)}</dl> : null}{item.failure_code ? <p className="failure">{item.failure_code}: {item.failure_reason}</p> : null}<small>{date(item.started_at)} → {date(item.ready_at)}</small></article>;
  }) : <Empty text="No restore operations have been journaled." />}</div>;
}

function Artifacts({ artifacts }: { artifacts: ArtifactRecovery[] }) {
  return <div className="operations-grid">{artifacts.length ? artifacts.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.recovery_class}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.upstream_repository ?? "local artifact set"}</h3><p>{item.upstream_commit_sha ? `Exact revision ${item.upstream_commit_sha.slice(0, 12)}…` : "No exact upstream revision; this artifact cannot be rehydrated."}</p><dl><dt>Expected files</dt><dd>{item.expected_files.length}</dd><dt>Verified files</dt><dd>{item.verified_files.length}</dd><dt>Bytes</dt><dd>{bytes(item.bytes_recovered)} / {bytes(item.bytes_total)}</dd><dt>Duration</dt><dd>{seconds(item.duration_seconds)}</dd></dl>{item.failure_code ? <p className="failure">{item.failure_code}: {item.failure_reason}</p> : null}</article>) : <Empty text="No artifact recovery operations exist." />}</div>;
}

function Policies({ policies }: { policies: RecoveryPolicy[] }) {
  return <div className="operations-grid">{policies.length ? policies.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.asset_class} · REV {item.revision}</span><span className={`status-chip ${item.active ? "verified" : "archived"}`}>{item.active ? "ACTIVE" : "SUPERSEDED"}</span></div><h3>{item.name}</h3><p>{item.rationale}</p><dl><dt>Backup method</dt><dd>{item.backup_method}</dd><dt>RPO target</dt><dd>{item.rpo_seconds == null ? "not applicable" : duration(item.rpo_seconds)}</dd><dt>RTO target</dt><dd>{item.rto_target_seconds == null ? "not stated" : duration(item.rto_target_seconds)}</dd><dt>Retention</dt><dd>{item.retention_days} days · keep {item.minimum_verified_backups} verified</dd><dt>Verification</dt><dd>{item.restore_verification}</dd><dt>Encryption</dt><dd>{item.encryption_required ? "required" : "not required"}</dd></dl></article>) : <Empty text="No recovery policies have been seeded." />}</div>;
}

function Assets({ assets }: { assets: RecoveryAsset[] }) {
  return <div className="operations-grid">{assets.length ? assets.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.asset_class}</span><span className={`status-chip ${stateClass(item.readiness)}`}>{item.readiness.replaceAll("_", " ")}</span></div><h3>{item.name}</h3><p>{item.notes}</p><dl><dt>Owner</dt><dd>{item.owner}</dd><dt>Location</dt><dd>{item.location}</dd><dt>Backup</dt><dd>{item.backup_method}</dd><dt>Restore</dt><dd>{item.restore_method}</dd><dt>Rebuild</dt><dd>{item.rebuild_method ?? "not rebuildable"}</dd><dt>Depends on</dt><dd>{item.dependencies.length ? item.dependencies.join(", ") : "nothing"}</dd></dl></article>) : <Empty text="The recovery asset inventory is empty." />}</div>;
}

function HistoryView({ backups, restores }: { backups: BackupSet[]; restores: RestoreOperation[] }) {
  const entries = [
    ...backups.map((item) => ({ at: item.completed_at ?? item.created_at, title: `${item.backup_id} · ${item.state}`, detail: item.failure_reason ?? item.reason })),
    ...restores.map((item) => ({ at: item.started_at, title: `restore ${item.backup_id} · ${item.state}`, detail: item.failure_reason ?? `attempt ${item.attempt}` })),
  ].sort((a, b) => b.at.localeCompare(a.at));
  return <div className="operations-timeline">{entries.length ? entries.map((item, index) => <article className="panel" key={`${item.at}-${index}`}><History size={16} /><div><strong>{item.title}</strong><p>{item.detail}</p><small>{date(item.at)}</small></div></article>) : <Empty text="No recovery history exists yet." />}</div>;
}

function Empty({ text }: { text: string }) { return <div className="state-card"><ShieldAlert size={18} />{text}</div>; }
