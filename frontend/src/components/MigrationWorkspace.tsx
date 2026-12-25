import { FormEvent, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, DatabaseZap, Pause, Play, RefreshCw, ShieldAlert, XCircle } from "lucide-react";

import { api, operatorCredentialReference } from "../lib/api";
import { TabList, TabPanel } from "./TabList";
import type { TabDescriptor } from "./TabList";
import type { MigrationCutoverOperation, MigrationEvent, MigrationPlan, MigrationValidationSnapshot } from "../types";
import { formatDecimal, formatDateTime } from "../lib/format";

type Tab = "overview" | "plans" | "validation" | "cutover" | "history";
const migrationTabs: TabDescriptor<Tab>[] = [
  { key: "overview", label: "overzicht" }, { key: "plans", label: "plannen" },
  { key: "validation", label: "validatie" }, { key: "cutover", label: "cutover" },
  { key: "history", label: "geschiedenis" },
];
const historicalStates = new Set(["ROLLED_BACK", "FAILED", "CANCELLED"]);
const attentionStates = new Set(["MANUAL_INTERVENTION_REQUIRED"]);
const cancellableStates = new Set([
  "PLANNED", "PREFLIGHT", "READY", "BACKFILLING", "BACKFILL_PAUSED", "BACKFILL_COMPLETE",
  "VALIDATING", "VALIDATION_FAILED", "READY_FOR_SHADOW", "SHADOWING", "READY_FOR_CUTOVER", "CUTOVER_PREPARING",
]);
const short = (value: string) => `${value.slice(0, 12)}${value.length > 12 ? "…" : ""}`;

export function MigrationWorkspace({ targetPlanId }: { targetPlanId?: string | null } = {}) {
  const sessionCredential = operatorCredentialReference();
  const [token, setToken] = useState(sessionCredential ?? "");
  const [tab, setTab] = useState<Tab>(targetPlanId ? "plans" : "overview");
  const [plans, setPlans] = useState<MigrationPlan[]>([]);
  const [validations, setValidations] = useState<MigrationValidationSnapshot[]>([]);
  const [cutovers, setCutovers] = useState<MigrationCutoverOperation[]>([]);
  const [events, setEvents] = useState<MigrationEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  async function refresh() {
    if (!token) return;
    setLoading(true); setError(null);
    try {
      const [nextPlans, nextCutovers, nextEvents] = await Promise.all([
        api.migrationPlans(token), api.migrationCutovers(token), api.migrationEvents(token),
      ]);
      const snapshots = (await Promise.all(nextPlans.map((plan) => api.migrationValidations(plan.id, token)))).flat();
      setPlans(nextPlans); setCutovers(nextCutovers); setEvents(nextEvents); setValidations(snapshots);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Migratiestatus niet beschikbaar"); }
    finally { setLoading(false); }
  }
  async function mutate(action: () => Promise<unknown>, message: string) {
    setError(null); setNotice(null);
    try { await action(); setNotice(message); await refresh(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Migratieactie geweigerd"); }
  }
  useEffect(() => { if (sessionCredential) void refresh(); }, [sessionCredential]);
  useEffect(() => { if (targetPlanId) setTab("plans"); }, [targetPlanId]);
  async function create(event: FormEvent) {
    event.preventDefault();
    await mutate(() => api.createMigrationPlan(JSON.parse(draft) as object, token), "Onveranderlijk migratieplan vastgelegd; er is nog geen werk op het dataplane gestart.");
  }

  const currentPlans = plans.filter((item) => !historicalStates.has(item.state) && !attentionStates.has(item.state));
  const attentionPlans = plans.filter((item) => attentionStates.has(item.state));
  const currentAndAttention = [...currentPlans, ...attentionPlans];
  const currentPlanIds = new Set(currentAndAttention.map((item) => item.id));
  const completed = currentAndAttention.reduce((sum, item) => sum + item.completed_items, 0);
  const expected = currentAndAttention.reduce((sum, item) => sum + item.total_expected_items, 0);
  const latestValidation = new Map<string, MigrationValidationSnapshot>();
  for (const item of [...validations].sort((left, right) => left.created_at.localeCompare(right.created_at))) {
    latestValidation.set(item.migration_plan_id, item);
  }
  const latestCutover = new Map<string, MigrationCutoverOperation>();
  for (const item of [...cutovers].sort((left, right) => left.started_at.localeCompare(right.started_at))) {
    latestCutover.set(item.migration_plan_id, item);
  }
  const currentPromotionEligible = currentAndAttention.filter((plan) => {
    const snapshot = latestValidation.get(plan.id);
    return plan.state === "READY_FOR_CUTOVER" && snapshot?.generation === plan.generation && snapshot.project_promotion_eligible;
  }).length;
  const cutoversNeedingAttention = cutovers.filter((item) => currentPlanIds.has(item.migration_plan_id)
    && !["COMMITTED", "ROLLED_BACK"].includes(item.stage)).length;
  const targetPlan = plans.find((item) => item.id === targetPlanId);
  const targetPlanMissing = Boolean(targetPlanId && token && !loading && !error && !targetPlan);
  const targetPlanIsHistorical = Boolean(targetPlan && historicalStates.has(targetPlan.state));
  const action = (plan: MigrationPlan, kind: "start" | "pause" | "cancel") => {
    const body = { expected_version: plan.version, actor: "operator-ui", reason: `Explicit ${kind} action from M13 operator workspace` };
    if (kind === "start") return api.startMigrationBackfill(plan.id, body, token);
    if (kind === "pause") return api.pauseMigrationBackfill(plan.id, body, token);
    return api.cancelMigration(plan.id, body, token);
  };

  return <div className="migration-stack">
    {!sessionCredential ? <form className="panel migration-boundary" onSubmit={(event) => { event.preventDefault(); void refresh(); }}><DatabaseZap size={26} /><div><span className="eyebrow">Beheer van stateful migraties</span><h2>Eerst shadow, gemeten bewijs, atomaire omschakeling</h2><p>ModelForge bewaart onveranderlijke intenties en checkpoints. Geregistreerde adapters beheren begrensde dataplane-bewerkingen; willekeurige code en rechtstreekse wijzigingen in productie worden niet aanvaard.</p></div><label htmlFor="migrations-operator-key">API-sleutel operator</label><input id="migrations-operator-key" name="operator-api-key" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" /><button type="submit" disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Migraties laden…" : "Migraties laden"}</button></form> : null}
    {error ? <div className="error-banner"><strong>Migratieactie geweigerd</strong><span>{error}</span></div> : null}
    {targetPlanMissing ? <div className="error-banner" role="status">Het geselecteerde migratieplan staat niet in de geladen index.</div> : null}
    {notice ? <div className="lifecycle-notice"><CheckCircle2 size={16} />{notice}</div> : null}
    <TabList idPrefix="migrations" label="Migratieweergaven" className="lifecycle-tabs" tabs={migrationTabs} active={tab} onSelect={setTab} />
    <TabPanel idPrefix="migrations" active={tab}>
    {tab === "overview" ? <><section className="migration-metrics"><Fact label="Huidige migraties" value={String(currentPlans.length)} /><Fact label="Voortgang huidige items" value={`${completed} / ${expected}`} /><Fact label="Aandacht van de operator" value={String(attentionPlans.length)} /><Fact label="Cutovers die aandacht vragen" value={String(cutoversNeedingAttention)} /><Fact label="Huidige projectpromotie mogelijk" value={String(currentPromotionEligible)} /></section><article className="panel migration-warning"><ShieldAlert size={20} /><div><strong>LAB is geen projectproductie</strong><p>Een geïsoleerde technische cutover kan slagen terwijl projectgeschiktheid of externe validatie geblokkeerd blijft. Beide oordelen worden onafhankelijk getoond.</p></div></article></> : null}
    {tab === "plans" ? <>
      <form className="panel migration-plan-form" onSubmit={create}><div><span className="eyebrow">Onveranderlijk plan</span><h3>Gecontroleerde adapterintentie vastleggen</h3><p>Plak het getypeerde API-contract met exacte project-, capability-, bron-, doel-, goedkeurings- en beleidsidentiteiten.</p></div><textarea aria-label="JSON van migratieplan" value={draft} onChange={(event) => setDraft(event.target.value)} placeholder='{"migration_class":"REQUIRES_REINDEX", ...}' /><button disabled={!token || !draft}>Alleen plan aanmaken</button></form>
      <section className="migration-plan-section" aria-labelledby="current-migrations-heading">
        <h3 id="current-migrations-heading">Huidige migraties ({currentPlans.length})</h3>
        {currentPlans.length ? <div className="migration-list">{currentPlans.map((plan) => <PlanCard key={plan.id} plan={plan} validation={latestValidation.get(plan.id)} cutover={latestCutover.get(plan.id)} mutate={mutate} action={action} isQuickJumpTarget={plan.id === targetPlanId} status="current" />)}</div> : <p className="migration-empty">Geen huidige migratieplannen.</p>}
      </section>
      <section className="migration-plan-section migration-attention" aria-labelledby="migration-attention-heading">
        <h3 id="migration-attention-heading">Aandacht van de operator nodig ({attentionPlans.length})</h3>
        {attentionPlans.length ? <div className="migration-list">{attentionPlans.map((plan) => <PlanCard key={plan.id} plan={plan} validation={latestValidation.get(plan.id)} cutover={latestCutover.get(plan.id)} mutate={mutate} action={action} isQuickJumpTarget={plan.id === targetPlanId} status="attention" />)}</div> : <p className="migration-empty">Geen enkele migratie vraagt aandacht van de operator.</p>}
      </section>
      <details className="migration-history" open={targetPlanIsHistorical}>
        <summary>Historische migraties ({plans.filter((item) => historicalStates.has(item.state)).length})</summary>
        {plans.some((item) => historicalStates.has(item.state)) ? <div className="migration-list">{plans.filter((item) => historicalStates.has(item.state)).map((plan) => <PlanCard key={plan.id} plan={plan} validation={latestValidation.get(plan.id)} cutover={latestCutover.get(plan.id)} isQuickJumpTarget={plan.id === targetPlanId} status="historical" />)}</div> : <p className="migration-empty">Geen historische migratieplannen.</p>}
      </details>
    </> : null}
    {tab === "validation" ? <div className="migration-list">{validations.map((item) => <article className="panel migration-card" key={item.id}><div className="migration-title"><div><span className="eyebrow">Validatiesnapshot</span><h3>{short(item.migration_plan_id)}</h3></div><span className={`status-chip ${item.passed ? "completed" : "failed"}`}>{item.passed ? "technisch geslaagd" : "geblokkeerd"}</span></div><div className="migration-eligibility"><Fact label="Technische cutover" value={item.technical_cutover_eligible ? "mogelijk" : "geblokkeerd"} /><Fact label="Projectpromotie" value={item.project_promotion_eligible ? "mogelijk" : "geblokkeerd"} /><Fact label="Volledigheid" value={`${item.actual_count}/${item.expected_count}`} /><Fact label="Kritieke regressies" value={String(item.critical_regressions)} /></div>{item.blockers.map((blocker) => <div className="migration-blocker" key={blocker}><AlertTriangle size={14} />{blocker.replaceAll("_", " ").toLowerCase()}</div>)}<code>{item.snapshot_fingerprint}</code></article>)}</div> : null}
    {tab === "cutover" ? <div className="migration-list">{cutovers.map((item) => <article className="panel migration-card" key={item.id}><div className="migration-title"><div><span className="eyebrow">Journaal atomaire cutover</span><h3>{short(item.id)}</h3></div><span className={`status-chip ${item.stage.toLowerCase()}`}>{item.stage}</span></div><Fact label="Exacte bron" value={item.source_before} /><Fact label="Exact doel" value={item.target_after} /><Fact label="Duur omschakeling" value={item.switch_duration_ms == null ? "niet gerapporteerd" : `${formatDecimal(item.switch_duration_ms, 1)} ms`} /><Fact label="Duur rollback" value={item.rollback_duration_ms == null ? "niet uitgevoerd" : `${formatDecimal(item.rollback_duration_ms, 1)} ms`} />{item.failure_code ? <div className="migration-blocker"><AlertTriangle size={14} />{item.failure_code}</div> : null}</article>)}</div> : null}
    {tab === "history" ? <div className="migration-timeline">{events.map((item) => <article key={item.id}><i /><div><span>{formatDateTime(item.occurred_at)} · {item.actor}</span><strong>{item.event_type.replaceAll("_", " ")}</strong><p>{item.reason}</p><code>{item.before_state ?? "nieuw"} → {item.after_state ?? item.before_state}</code></div></article>)}</div> : null}
    </TabPanel>
  </div>;
}

function PlanCard({ plan, validation, cutover, mutate, action, isQuickJumpTarget, status }: {
  plan: MigrationPlan;
  validation?: MigrationValidationSnapshot;
  cutover?: MigrationCutoverOperation;
  mutate?: (action: () => Promise<unknown>, message: string) => Promise<void>;
  action?: (plan: MigrationPlan, kind: "start" | "pause" | "cancel") => Promise<unknown>;
  isQuickJumpTarget?: boolean;
  status: "current" | "attention" | "historical";
}) {
  const validSnapshot = validation?.generation === plan.generation ? validation : undefined;
  const validCutover = cutover?.generation === plan.generation ? cutover : undefined;
  const percent = plan.total_expected_items > 0 ? Math.min(100, Math.round((plan.completed_items / plan.total_expected_items) * 100)) : 0;
  const label = status === "attention" ? "Aandacht van de operator nodig" : status === "historical" ? "Historisch record · Geschiedenis (alleen lezen)" : "Huidige migratie";
  return <article className="panel migration-card">
    {isQuickJumpTarget ? <span className="eyebrow">Snelsprongdoel</span> : null}
    <div className="migration-title"><div><span className="eyebrow">{label}</span><span className="migration-class">{plan.environment} · {plan.migration_class}</span><h3>{plan.source_data_target} → {plan.target_shadow_target}</h3></div><span className={`status-chip ${plan.state.toLowerCase()}`}>{plan.state}</span></div>
    {status === "attention" ? <p className="migration-attention-message">Afstemming vereist. Bekijk het cutover-journaal en de gemeten externe waarheid via de geregistreerde adapter voordat je een afstemmingsresultaat vastlegt.</p> : null}
    <div className="migration-progress"><span style={{ width: `${percent}%` }} /></div>
    <div className="migration-eligibility"><Fact label="Voortgang" value={`${plan.completed_items}/${plan.total_expected_items} (${percent}%)`} /><Fact label="Checkpoint" value={plan.last_cursor ?? "niet gestart"} /><Fact label="Validatiesnapshot" value={validSnapshot ? `generatie ${validSnapshot.generation}` : validation ? "verouderde generatie" : "niet geregistreerd"} /><Fact label="Technische cutover" value={status === "attention" ? "niet bewezen in afwachting van afstemming" : validSnapshot ? (validSnapshot.technical_cutover_eligible ? "mogelijk" : "geblokkeerd") : "niet bewezen"} /><Fact label="Projectpromotie volgens snapshot" value={status === "attention" ? (validSnapshot?.project_promotion_eligible ? "snapshot: mogelijk; afstemming vereist" : "momenteel niet mogelijk") : plan.state === "READY_FOR_CUTOVER" && validSnapshot?.project_promotion_eligible ? "mogelijk" : validSnapshot?.project_promotion_eligible ? "snapshot: mogelijk; huidige status nog niet gereed" : validSnapshot ? "niet mogelijk" : "niet bewezen"} /></div>
    {!validation ? <p className="migration-empty">Validatiebewijs niet geregistreerd.</p> : null}
    {validation && !validSnapshot ? <p className="migration-empty">De validatiesnapshot hoort bij generatie {validation.generation}; de huidige plangeneratie is {plan.generation}.</p> : null}
    {validSnapshot?.blockers.map((blocker) => <div className="migration-blocker" key={blocker}><AlertTriangle size={14} />{blocker.replaceAll("_", " ").toLowerCase()}</div>)}
    <section className="migration-context" aria-label="Voorbeeld van migratieplan">
      <strong>Planvoorbeeld</strong>
      <div className="migration-eligibility"><Fact label="Project" value={short(plan.project_id)} /><Fact label="Projectkoppeling" value={short(plan.project_binding_id)} /><Fact label="Capability-contract" value={short(plan.capability_contract_id)} /><Fact label="Bron-/doelruimtes" value={`${plan.source_space_ref} → ${plan.target_space_id}`} /><Fact label="Corpusrevisie" value={plan.corpus_revision} /><Fact label="Migratiebeleid" value={plan.migration_policy_revision} /><Fact label="Levenscyclusgoedkeuring" value={short(plan.lifecycle_approval_id)} /><Fact label="Rollbackdoel" value={plan.rollback_target_ref} /><Fact label="Bewaartermijn rollback" value={`${plan.rollback_retention_days} dagen`} /></div>
    </section>
    <section className="migration-context" aria-label="Cutover- en rollbackcontext">
      <strong>Cutover en rollback</strong>
      {validCutover ? <>
        <div className="migration-eligibility"><Fact label="Laatste cutover-journaal" value={`${validCutover.stage} · ${short(validCutover.id)}`} /><Fact label="Exacte bron / exact doel" value={`${validCutover.source_before} → ${validCutover.target_after}`} /><Fact label="Vingerafdruk externe status" value={validCutover.external_state_fingerprint} /><Fact label="Cutover gestart" value={validCutover.started_at} /><Fact label="Cutover afgerond" value={validCutover.finished_at ?? "niet geregistreerd"} /><Fact label="Duur rollback" value={validCutover.rollback_duration_ms == null ? "niet gerapporteerd" : `${formatDecimal(validCutover.rollback_duration_ms, 1)} ms`} /><Fact label="Gezondheidsbewijs" value={Object.keys(validCutover.health_evidence).length ? "geregistreerd" : "niet geregistreerd"} /></div>
        {validCutover.failure_code ? <div className="migration-blocker"><AlertTriangle size={14} />{validCutover.failure_code}</div> : null}
      </> : cutover ? <p className="migration-empty">Het laatste cutover-journaal hoort bij generatie {cutover.generation}; de huidige plangeneratie is {plan.generation}. Dit record is verouderd voor het huidige plan.</p> : <p className="migration-empty">Cutover-journaal niet geregistreerd.</p>}
      {plan.state === "CUTOVER_COMMITTED" ? <p className="migration-current-cutover">De cutover is vastgelegd. Het plan bewaart rollbackdoel {plan.rollback_target_ref} en een bewaarbeleid van {plan.rollback_retention_days} dagen. Controleer de huidige adaptersnapshot en de gezondheid van de bron vóór een rollback.</p> : null}
      {plan.state === "ROLLED_BACK" ? <p className="migration-current-cutover">Rollback uitgevoerd naar het vastgelegde doel van het plan: {plan.rollback_target_ref}.</p> : null}
    </section>
    <div className="migration-identities"><code>adapter {plan.adapter.key}@{plan.adapter.version}</code><code>plan {plan.plan_fingerprint}</code><code>goedkeuring {plan.approval_fingerprint}</code><code>validatiebeleid {plan.validation_policy_revision_id}</code></div>
    {status === "historical" ? <p className="migration-empty">Geschiedenis (alleen lezen). Er zijn geen backfill-acties beschikbaar voor deze migratie.</p> : null}
    {status !== "historical" && mutate && action ? <div className="migration-actions">{["READY", "BACKFILL_PAUSED"].includes(plan.state) ? <button onClick={() => mutate(() => action(plan, "start"), "Backfill op de achtergrond expliciet gestart of hervat.")}><Play size={14} />Starten/hervatten</button> : null}{plan.state === "BACKFILLING" ? <button onClick={() => mutate(() => action(plan, "pause"), "Pauze van de backfill duurzaam vastgelegd.")}><Pause size={14} />Pauzeren</button> : null}{cancellableStates.has(plan.state) ? <button onClick={() => mutate(() => action(plan, "cancel"), "Migratie geannuleerd zonder bewaard bewijs te verwijderen.")}><XCircle size={14} />Annuleren</button> : null}</div> : null}
  </article>;
}

function Fact({ label, value }: { label: string; value: string }) { return <div className="migration-fact"><span>{label}</span><strong>{value}</strong></div>; }
