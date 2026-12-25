import { useEffect, useState } from "react";
import { Archive, CheckCircle2, Clock3, DatabaseBackup, FileCheck2, HardDriveDownload, History, LockKeyhole, RefreshCw, ShieldAlert } from "lucide-react";

import { api, operatorCredentialReference } from "../lib/api";
import { TabList, TabPanel } from "./TabList";
import type { ArtifactRecovery, BackupCapacityEstimate, BackupSet, RecoveryAsset, RecoveryDashboard, RecoveryPolicy, RecoveryRetentionPreview, RestoreOperation, RestorePlan } from "../types";
import { formatDecimal, formatDateTime } from "../lib/format";

type Tab = "readiness" | "backups" | "verification" | "plans" | "restores" | "artifacts" | "policies" | "assets" | "history";
const tabs: Array<{ key: Tab; label: string }> = [
  { key: "readiness", label: "Herstelgereedheid" }, { key: "backups", label: "Back-upsets" },
  { key: "verification", label: "Verificatie" }, { key: "plans", label: "Herstelplannen" },
  { key: "restores", label: "Herstellingen" }, { key: "artifacts", label: "Artifactherstel" },
  { key: "policies", label: "Beleidsregels" }, { key: "assets", label: "Assets" },
  { key: "history", label: "Geschiedenis" },
];

interface RecoveryData {
  dashboard: RecoveryDashboard | null; policies: RecoveryPolicy[]; assets: RecoveryAsset[];
  backups: BackupSet[]; plans: RestorePlan[]; restores: RestoreOperation[];
  artifacts: ArtifactRecovery[]; capacity: BackupCapacityEstimate | null;
}
const empty: RecoveryData = { dashboard: null, policies: [], assets: [], backups: [], plans: [], restores: [], artifacts: [], capacity: null };

function date(value?: string | null): string { return value ? formatDateTime(value) : "—"; }
function bytes(value?: number | null): string { return value == null ? "onbekend" : `${formatDecimal(value / 1024 ** 3, 2)} GiB`; }
function seconds(value?: number | null): string { return value == null ? "niet gemeten" : `${formatDecimal(value, 2)} s`; }
function duration(value?: number | null): string {
  if (value == null) return "niet gemeten";
  if (value < 90) return `${formatDecimal(value, 1)} s`;
  if (value < 5400) return `${formatDecimal(value / 60, 1)} min`;
  return `${formatDecimal(value / 3600, 1)} u`;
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
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Herstelstatus niet beschikbaar"); }
    finally { setLoading(false); }
  }
  async function run(action: () => Promise<unknown>, message: string, refreshAfter = true) {
    setError(null); setNotice(null);
    try { await action(); setNotice(message); if (refreshAfter) await refresh(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Herstelactie mislukt"); }
  }
  useEffect(() => { if (sessionCredential) void refresh(); }, [sessionCredential]);

  return <div className="operations-stack">
    {!sessionCredential ? <form className="panel operations-boundary" onSubmit={(event) => { event.preventDefault(); void refresh(); }}><LockKeyhole size={25} /><div><span className="eyebrow">Gemeten herstel</span><h2>Geverifieerde back-ups, herstelplannen en gemeten herstel</h2><p>Elk cijfer hier is gemeten. Een back-up telt pas mee zodra de hashes van manifest en payload kloppen, en een herstelling is pas READY zodra de herstelde status is vergeleken met de status waarvan een back-up is gemaakt.</p></div><label htmlFor="recovery-operator-key">API-sleutel operator</label><input id="recovery-operator-key" name="operator-api-key" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" /><button type="submit" disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Herstel laden…" : "Herstel laden"}</button></form> : null}
    {error ? <div className="error-banner"><strong>Herstelweergave niet beschikbaar</strong><span>{error}. Er wordt geen beschermde status afgeleid.</span></div> : null}
    {notice ? <div className="lifecycle-notice"><CheckCircle2 size={16} />{notice}</div> : null}
    <TabList idPrefix="recovery" label="Herstelweergaven" className="lifecycle-tabs operations-tabs" tabs={tabs} active={tab} onSelect={setTab} />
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
  if (!current) return <Empty text="Er is geen herstelstatus geladen. Geef een operatorsleutel op om het gemeten herstel te bekijken." />;
  return <><section className="operations-summary">
    <article className="panel"><DatabaseBackup /><span className="eyebrow">Laatste geverifieerde back-up</span><h3>{current.latest_verified_backup_id ?? "Geen"}</h3><p>{current.latest_verified_backup_id ? `Geverifieerd op ${date(current.latest_verified_backup_at)}` : "De gezaghebbende status is momenteel onbeschermd."}</p></article>
    <article className="panel"><Clock3 /><span className="eyebrow">Leeftijd back-up</span><h3>{current.latest_verified_backup_age_seconds == null ? "—" : duration(current.latest_verified_backup_age_seconds)}</h3><p>{current.stale_backup ? `Verouderd ten opzichte van een beleidsvenster van ${(current.backup_staleness_threshold_seconds / 3600).toFixed(1)} u` : "Binnen het herstelbeleidsvenster"}</p></article>
    <article className="panel"><FileCheck2 /><span className="eyebrow">Schemarevisie</span><h3>{current.latest_verified_schema_revision ?? "—"}</h3><p>Herstel naar een tijdstip: {current.point_in_time_support === "SUPPORTED" ? "ondersteund" : "niet ondersteund"}</p></article>
    <article className="panel"><HardDriveDownload /><span className="eyebrow">Waargenomen RTO / RPO</span><h3>{duration(current.observed_restore_seconds)}</h3><p>Gegevensverlies {duration(current.observed_rpo_seconds)} · laatste oefening {date(current.last_restore_rehearsal_at)} ({current.last_restore_rehearsal_state ?? "geen"})</p></article>
  </section>
  <section className="operations-section-title"><div><span className="eyebrow">Dekking</span><h2>{(current.coverage_ratio * 100).toFixed(0)}% van de geclassificeerde assets is beschermd, opnieuw op te halen of extern beheerd</h2><p>{current.unprotected_assets.length ? `Onbeschermd: ${current.unprotected_assets.join(", ")}` : "Geen enkel geclassificeerd asset is onbeschermd."} Beschermd: {bytes(current.estimated_protected_bytes)} gekopieerd · {bytes(current.estimated_rehydratable_bytes)} opnieuw op te halen via manifest.</p></div><div className="recovery-retention-actions"><button disabled={!token} onClick={() => run(async () => { setRetentionPreviewState({ token, value: await api.recoveryRetentionPreview(token) }); }, "Voorbeeld van bewaring (alleen lezen) geladen.", false)}><RefreshCw size={15} />Bewaring voorvertonen</button><button disabled={!token || !retentionPreview || retentionPreview.active_restore_in_progress || retentionPreview.expiring_backup_ids.length === 0} onClick={() => run(async () => { await api.applyRecoveryRetention(token); setRetentionPreviewState(null); }, "Bewaring uitgevoerd; de laatste geverifieerde back-up blijft altijd behouden.")}><Archive size={15} />Bewaring toepassen</button></div></section>
  {retentionPreview ? <section className="panel recovery-retention-preview" aria-label="Voorbeeld van bewaring">
    <div><span className="eyebrow">Voorbeeld (alleen lezen) · {retentionPreview.policy_key} · rev. {retentionPreview.policy_revision}</span><h3>Bewaarbeslissingen per {date(retentionPreview.observed_at)}</h3><p>Bewaart minstens {retentionPreview.minimum_verified_backups} geverifieerde back-ups. Bij het toepassen van bewaring worden de actuele records en het beleid opnieuw berekend, dus het resultaat kan afwijken als een van beide wijzigt.</p>{retentionPreview.active_restore_in_progress ? <p className="failure">Er loopt een herstelling. Bewaring is geblokkeerd en er zou geen back-up verlopen.</p> : null}</div>
    <div className="recovery-retention-lists">
      <article><h4>Zou bewaard worden ({retentionPreview.retained_backup_ids.length})</h4>{retentionPreview.retained_backup_ids.length ? <ul>{retentionPreview.decisions.filter((item) => item.decision === "RETAIN").map((item) => <li key={item.backup_id}><code>{item.backup_id}</code><span>{item.current_state.replaceAll("_", " ")} · {item.reason.replaceAll("_", " ").toLowerCase()}</span></li>)}</ul> : <p>Geen enkele back-up in de huidige bewaarset zou bewaard worden.</p>}</article>
      <article><h4>Zou verlopen ({retentionPreview.expiring_backup_ids.length})</h4>{retentionPreview.expiring_backup_ids.length ? <ul>{retentionPreview.decisions.filter((item) => item.decision === "EXPIRE").map((item) => <li key={item.backup_id}><code>{item.backup_id}</code><span>{item.current_state.replaceAll("_", " ")} · verloopt op {date(item.expires_at)}</span></li>)}</ul> : <p>Momenteel komt geen enkele back-up in aanmerking om te verlopen.</p>}</article>
    </div>
  </section> : null}
  <div className="operations-grid">{current.readiness.map((item) => <article className="panel operation-card" key={item.asset_key}><div><span className="eyebrow">{item.asset_class}</span><span className={`status-chip ${stateClass(item.readiness)}`}>{item.readiness.replaceAll("_", " ")}</span></div><h3>{item.asset_name}</h3><p>{item.detail}</p><dl><dt>Beleid</dt><dd>{item.policy_key}</dd><dt>RPO-doel</dt><dd>{item.rpo_seconds == null ? "niet van toepassing" : duration(item.rpo_seconds)}</dd></dl></article>)}</div></>;
}

function Backups({ backups, capacity, token, run, targetBackupId }: { backups: BackupSet[]; capacity: BackupCapacityEstimate | null; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void>; targetBackupId?: string | null }) {
  const [backupId, setBackupId] = useState("");
  const selectedBackup = targetBackupId ? backups.find((item) => item.id === targetBackupId) : undefined;
  return <section>
    <div className="operations-section-title"><div><span className="eyebrow">Onveranderlijke snapshots</span><h2>Back-upsets en capaciteit van de bestemming</h2>{capacity ? <p>{capacity.detail}. {bytes(capacity.bytes_to_copy)} te kopiëren, {bytes(capacity.bytes_manifest_only)} enkel beschermd via manifest.</p> : <p>De capaciteit is nog niet uitgelezen.</p>}</div>
      <label>Nieuwe back-upidentiteit<input value={backupId} onChange={(event) => setBackupId(event.target.value)} placeholder="m15-nightly-0001" /></label>
      <button disabled={!token || backupId.length < 7} onClick={() => run(() => api.createBackupSet({ backup_id: backupId, reason: "Operator-initiated backup from the Recovery workspace" }, token), "Er is een back-upset gemaakt; verifieer die voordat hij kan worden hersteld.")}><DatabaseBackup size={15} />Back-up maken</button></div>
    {capacity && !capacity.sufficient ? <div className="error-banner"><strong>Onvoldoende capaciteit op de bestemming</strong><span>{capacity.detail}. De back-up wordt geweigerd in plaats van de schijf vol te schrijven.</span></div> : null}
    {targetBackupId && !selectedBackup ? <p role="status">Back-upset {targetBackupId} staat niet in de geladen, begrensde back-upindex. Er is geen andere back-up geselecteerd.</p> : null}
    <div className="operations-grid">{backups.length ? backups.map((item) => <article className="panel operation-card" key={item.id} aria-label={`Back-upset ${item.id}`}>
      {item.id === targetBackupId ? <span className="eyebrow">Snelsprongdoel</span> : null}
      <div><span className="eyebrow">{item.policy_key} · rev. {item.policy_revision}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.backup_id}</h3><p>{item.restore_eligible ? "Kan worden hersteld" : "Kan niet worden hersteld"}{item.milestone ? ` · mijlpaal ${item.milestone}` : ""}{item.legal_hold ? " · juridische bewaring" : ""}</p><dl><dt>Schema</dt><dd>{item.schema_revision ?? "onbekend"}</dd><dt>Payload</dt><dd>{bytes(item.payload_bytes)}</dd><dt>Versleuteling</dt><dd>{item.encrypted ? `${item.encryption_algorithm} · ${item.encryption_key_id}` : "niet versleuteld"}</dd><dt>Manifest</dt><dd>{digest(item.manifest_sha256)}</dd><dt>Geverifieerd</dt><dd>{date(item.verified_at)}</dd><dt>Verloopt</dt><dd>{date(item.expires_at)}</dd></dl>{item.failure_code ? <p className="failure">{item.failure_code}: {item.failure_reason}</p> : null}{item.state === "CREATED" || item.state === "FAILED" ? <button disabled={!token} onClick={() => run(() => api.verifyBackupSet(item.id, token), `Back-up ${item.backup_id} is opnieuw geverifieerd tegen het manifest.`)}>Verifiëren</button> : null}</article>) : <Empty text="Er bestaan geen back-upsets. De gezaghebbende status van de ModelForge-server is onbeschermd tot er een geverifieerde back-up bestaat." />}</div>
  </section>;
}

function Verification({ backups }: { backups: BackupSet[] }) {
  return <div className="operations-grid">{backups.length ? backups.map((item) => {
    const verification = (item.verification_details?.verification ?? {}) as Record<string, unknown>;
    const checks = (verification.checks ?? {}) as Record<string, string>;
    return <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.encrypted ? "Versleuteld" : "Onversleuteld"}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.backup_id}</h3>{Object.keys(checks).length ? <dl>{Object.entries(checks).map(([name, value]) => <div key={name}><dt>{name.replaceAll("_", " ")}</dt><dd>{value}</dd></div>)}</dl> : <p>Deze back-up is nog niet geverifieerd.</p>}{item.failure_code ? <p className="failure">{item.failure_code}: {item.failure_reason}</p> : null}<small>{item.entries.length} manifestobject{item.entries.length === 1 ? "" : "en"}</small></article>;
  }) : <Empty text="Er is nog geen verificatiebewijs." />}</div>;
}

function Plans({ plans, token, run }: { plans: RestorePlan[]; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void> }) {
  return <div className="operations-grid">{plans.length ? plans.map((item) => {
    const preflight = item.preflight as { status?: string; checks?: Array<{ check: string; status: string; detail: string }>; failure_codes?: string[] };
    return <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.mode} · {item.target_environment}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state.replaceAll("_", " ")}</span></div><h3>{item.target_label}</h3><p>{item.backup_id} → {item.database_destination_redacted}</p><dl><dt>Artifacts</dt><dd>{item.artifact_strategy}</dd><dt>Geheimen</dt><dd>{item.secret_strategy}</dd><dt>Rekennodes</dt><dd>{item.node_strategy}</dd></dl>{preflight.checks?.length ? <dl>{preflight.checks.map((check) => <div key={check.check}><dt>{check.check.replaceAll("_", " ")}</dt><dd>{check.status} · {check.detail}</dd></div>)}</dl> : <p>Voor dit plan is nog geen voorcontrole uitgevoerd.</p>}{preflight.failure_codes?.length ? <p className="failure">{preflight.failure_codes.join(", ")}</p> : null}<button disabled={!token} onClick={() => run(() => api.restorePlanPreflight(item.id, token), "Voorcontrole van de herstelling afgerond; een herstelling mag pas starten als die geslaagd is.")}>Voorcontrole uitvoeren</button></article>;
  }) : <Empty text="Er bestaan geen herstelplannen. Een herstelling mag nooit de database als doel hebben waarop deze ModelForge-server draait." />}</div>;
}

function Restores({ restores }: { restores: RestoreOperation[] }) {
  return <div className="operations-grid">{restores.length ? restores.map((item) => {
    const validation = item.validation_result as { table_count?: number; fingerprint_identical?: boolean; differing_groups?: string[]; observed_rpo_seconds?: number | null };
    const diff = item.fingerprint_diff as { identical?: boolean; identical_table_count?: number; differences?: unknown[] };
    return <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.mode} · poging {item.attempt}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state.replaceAll("_", " ")}</span></div><h3>{item.backup_id}</h3><dl><dt>Gemeten RTO</dt><dd>{seconds(item.rto_seconds)}</dd><dt>Gemeten RPO</dt><dd>{seconds(item.rpo_seconds)}</dd><dt>Herstelde tabellen</dt><dd>{validation.table_count ?? "—"}</dd><dt>Semantische vingerafdruk</dt><dd>{diff.identical ? "identiek aan het back-uppunt" : `${diff.identical_table_count ?? 0} identiek · ${(diff.differences ?? []).length} afwijkend`}</dd><dt>Afwijkende onderdelen</dt><dd>{validation.differing_groups?.length ? validation.differing_groups.join(", ") : "geen"}</dd></dl>{Object.keys(item.phase_durations).length ? <dl>{Object.entries(item.phase_durations).map(([phase, value]) => <div key={phase}><dt>{phase.replaceAll("_", " ").toLowerCase()}</dt><dd>{formatDecimal(value, 2)} s</dd></div>)}</dl> : null}{item.failure_code ? <p className="failure">{item.failure_code}: {item.failure_reason}</p> : null}<small>{date(item.started_at)} → {date(item.ready_at)}</small></article>;
  }) : <Empty text="Er zijn geen herstelbewerkingen vastgelegd." />}</div>;
}

function Artifacts({ artifacts }: { artifacts: ArtifactRecovery[] }) {
  return <div className="operations-grid">{artifacts.length ? artifacts.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.recovery_class}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.upstream_repository ?? "lokale artifactset"}</h3><p>{item.upstream_commit_sha ? `Exacte revisie ${item.upstream_commit_sha.slice(0, 12)}…` : "Geen exacte upstream-revisie; dit artifact kan niet opnieuw worden opgehaald."}</p><dl><dt>Verwachte bestanden</dt><dd>{item.expected_files.length}</dd><dt>Geverifieerde bestanden</dt><dd>{item.verified_files.length}</dd><dt>Bytes</dt><dd>{bytes(item.bytes_recovered)} / {bytes(item.bytes_total)}</dd><dt>Duur</dt><dd>{seconds(item.duration_seconds)}</dd></dl>{item.failure_code ? <p className="failure">{item.failure_code}: {item.failure_reason}</p> : null}</article>) : <Empty text="Er zijn geen artifactherstelbewerkingen." />}</div>;
}

function Policies({ policies }: { policies: RecoveryPolicy[] }) {
  return <div className="operations-grid">{policies.length ? policies.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.asset_class} · rev. {item.revision}</span><span className={`status-chip ${item.active ? "verified" : "archived"}`}>{item.active ? "ACTIEF" : "VERVANGEN"}</span></div><h3>{item.name}</h3><p>{item.rationale}</p><dl><dt>Back-upmethode</dt><dd>{item.backup_method}</dd><dt>RPO-doel</dt><dd>{item.rpo_seconds == null ? "niet van toepassing" : duration(item.rpo_seconds)}</dd><dt>RTO-doel</dt><dd>{item.rto_target_seconds == null ? "niet opgegeven" : duration(item.rto_target_seconds)}</dd><dt>Bewaring</dt><dd>{item.retention_days} dagen · {item.minimum_verified_backups} geverifieerd bewaren</dd><dt>Verificatie</dt><dd>{item.restore_verification}</dd><dt>Versleuteling</dt><dd>{item.encryption_required ? "vereist" : "niet vereist"}</dd></dl></article>) : <Empty text="Er is nog geen herstelbeleid ingesteld." />}</div>;
}

function Assets({ assets }: { assets: RecoveryAsset[] }) {
  return <div className="operations-grid">{assets.length ? assets.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.asset_class}</span><span className={`status-chip ${stateClass(item.readiness)}`}>{item.readiness.replaceAll("_", " ")}</span></div><h3>{item.name}</h3><p>{item.notes}</p><dl><dt>Eigenaar</dt><dd>{item.owner}</dd><dt>Locatie</dt><dd>{item.location}</dd><dt>Back-up</dt><dd>{item.backup_method}</dd><dt>Herstel</dt><dd>{item.restore_method}</dd><dt>Herbouw</dt><dd>{item.rebuild_method ?? "niet herbouwbaar"}</dd><dt>Hangt af van</dt><dd>{item.dependencies.length ? item.dependencies.join(", ") : "niets"}</dd></dl></article>) : <Empty text="De inventaris van herstelbare assets is leeg." />}</div>;
}

function HistoryView({ backups, restores }: { backups: BackupSet[]; restores: RestoreOperation[] }) {
  const entries = [
    ...backups.map((item) => ({ at: item.completed_at ?? item.created_at, title: `${item.backup_id} · ${item.state}`, detail: item.failure_reason ?? item.reason })),
    ...restores.map((item) => ({ at: item.started_at, title: `herstelling ${item.backup_id} · ${item.state}`, detail: item.failure_reason ?? `poging ${item.attempt}` })),
  ].sort((a, b) => b.at.localeCompare(a.at));
  return <div className="operations-timeline">{entries.length ? entries.map((item, index) => <article className="panel" key={`${item.at}-${index}`}><History size={16} /><div><strong>{item.title}</strong><p>{item.detail}</p><small>{date(item.at)}</small></div></article>) : <Empty text="Er is nog geen herstelgeschiedenis." />}</div>;
}

function Empty({ text }: { text: string }) { return <div className="state-card"><ShieldAlert size={18} />{text}</div>; }
