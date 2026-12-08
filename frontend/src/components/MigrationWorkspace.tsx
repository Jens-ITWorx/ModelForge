import { FormEvent, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, DatabaseZap, Pause, Play, RefreshCw, ShieldAlert, XCircle } from "lucide-react";

import { api, operatorCredentialReference } from "../lib/api";
import { TabList, TabPanel } from "./TabList";
import type { TabDescriptor } from "./TabList";
import type { MigrationCutoverOperation, MigrationEvent, MigrationPlan, MigrationValidationSnapshot } from "../types";

type Tab = "overview" | "plans" | "validation" | "cutover" | "history";
const migrationTabs: TabDescriptor<Tab>[] = [
  { key: "overview", label: "overview" }, { key: "plans", label: "plans" },
  { key: "validation", label: "validation" }, { key: "cutover", label: "cutover" },
  { key: "history", label: "history" },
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
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Migration state unavailable"); }
    finally { setLoading(false); }
  }
  async function mutate(action: () => Promise<unknown>, message: string) {
    setError(null); setNotice(null);
    try { await action(); setNotice(message); await refresh(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Migration action denied"); }
  }
  useEffect(() => { if (sessionCredential) void refresh(); }, [sessionCredential]);
  useEffect(() => { if (targetPlanId) setTab("plans"); }, [targetPlanId]);
  async function create(event: FormEvent) {
    event.preventDefault();
    await mutate(() => api.createMigrationPlan(JSON.parse(draft) as object, token), "Immutable migration plan recorded; no data-plane work has started.");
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
    {!sessionCredential ? <form className="panel migration-boundary" onSubmit={(event) => { event.preventDefault(); void refresh(); }}><DatabaseZap size={26} /><div><span className="eyebrow">M13 · STATEFUL MIGRATION CONTROL</span><h2>Shadow first, measured evidence, atomic switch</h2><p>ModelForge stores immutable intent and checkpoints. Registered adapters own bounded data-plane operations; arbitrary code and direct production mutation are not accepted.</p></div><label htmlFor="migrations-operator-key">Operator API key</label><input id="migrations-operator-key" name="operator-api-key" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" /><button type="submit" disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Loading…" : "Load migrations"}</button></form> : null}
    {error ? <div className="error-banner"><strong>Migration action denied</strong><span>{error}</span></div> : null}
    {targetPlanMissing ? <div className="error-banner" role="status">The selected migration plan is not in the loaded index.</div> : null}
    {notice ? <div className="lifecycle-notice"><CheckCircle2 size={16} />{notice}</div> : null}
    <TabList idPrefix="migrations" label="Migration views" className="lifecycle-tabs" tabs={migrationTabs} active={tab} onSelect={setTab} />
    <TabPanel idPrefix="migrations" active={tab}>
    {tab === "overview" ? <><section className="migration-metrics"><Fact label="Current migrations" value={String(currentPlans.length)} /><Fact label="Current item progress" value={`${completed} / ${expected}`} /><Fact label="Operator attention" value={String(attentionPlans.length)} /><Fact label="Cutovers requiring attention" value={String(cutoversNeedingAttention)} /><Fact label="Current project-promotion eligible" value={String(currentPromotionEligible)} /></section><article className="panel migration-warning"><ShieldAlert size={20} /><div><strong>LAB is not project production</strong><p>An isolated technical cutover can pass while project fit or external validation remains blocked. The two verdicts are displayed independently.</p></div></article></> : null}
    {tab === "plans" ? <>
      <form className="panel migration-plan-form" onSubmit={create}><div><span className="eyebrow">IMMUTABLE PLAN</span><h3>Record reviewed adapter intent</h3><p>Paste the typed API contract with exact project, capability, source, target, approval and policy identities.</p></div><textarea aria-label="Migration plan JSON" value={draft} onChange={(event) => setDraft(event.target.value)} placeholder='{"migration_class":"REQUIRES_REINDEX", ...}' /><button disabled={!token || !draft}>Create plan only</button></form>
      <section className="migration-plan-section" aria-labelledby="current-migrations-heading">
        <h3 id="current-migrations-heading">Current migrations ({currentPlans.length})</h3>
        {currentPlans.length ? <div className="migration-list">{currentPlans.map((plan) => <PlanCard key={plan.id} plan={plan} validation={latestValidation.get(plan.id)} cutover={latestCutover.get(plan.id)} mutate={mutate} action={action} isQuickJumpTarget={plan.id === targetPlanId} status="current" />)}</div> : <p className="migration-empty">No current migration plans.</p>}
      </section>
      <section className="migration-plan-section migration-attention" aria-labelledby="migration-attention-heading">
        <h3 id="migration-attention-heading">Needs operator attention ({attentionPlans.length})</h3>
        {attentionPlans.length ? <div className="migration-list">{attentionPlans.map((plan) => <PlanCard key={plan.id} plan={plan} validation={latestValidation.get(plan.id)} cutover={latestCutover.get(plan.id)} mutate={mutate} action={action} isQuickJumpTarget={plan.id === targetPlanId} status="attention" />)}</div> : <p className="migration-empty">No migrations require operator attention.</p>}
      </section>
      <details className="migration-history" open={targetPlanIsHistorical}>
        <summary>Historical migrations ({plans.filter((item) => historicalStates.has(item.state)).length})</summary>
        {plans.some((item) => historicalStates.has(item.state)) ? <div className="migration-list">{plans.filter((item) => historicalStates.has(item.state)).map((plan) => <PlanCard key={plan.id} plan={plan} validation={latestValidation.get(plan.id)} cutover={latestCutover.get(plan.id)} isQuickJumpTarget={plan.id === targetPlanId} status="historical" />)}</div> : <p className="migration-empty">No historical migration plans.</p>}
      </details>
    </> : null}
    {tab === "validation" ? <div className="migration-list">{validations.map((item) => <article className="panel migration-card" key={item.id}><div className="migration-title"><div><span className="eyebrow">VALIDATION SNAPSHOT</span><h3>{short(item.migration_plan_id)}</h3></div><span className={`status-chip ${item.passed ? "completed" : "failed"}`}>{item.passed ? "technical pass" : "blocked"}</span></div><div className="migration-eligibility"><Fact label="Technical cutover" value={item.technical_cutover_eligible ? "eligible" : "blocked"} /><Fact label="Project promotion" value={item.project_promotion_eligible ? "eligible" : "blocked"} /><Fact label="Completeness" value={`${item.actual_count}/${item.expected_count}`} /><Fact label="Critical regressions" value={String(item.critical_regressions)} /></div>{item.blockers.map((blocker) => <div className="migration-blocker" key={blocker}><AlertTriangle size={14} />{blocker.replaceAll("_", " ").toLowerCase()}</div>)}<code>{item.snapshot_fingerprint}</code></article>)}</div> : null}
    {tab === "cutover" ? <div className="migration-list">{cutovers.map((item) => <article className="panel migration-card" key={item.id}><div className="migration-title"><div><span className="eyebrow">ATOMIC CUTOVER JOURNAL</span><h3>{short(item.id)}</h3></div><span className={`status-chip ${item.stage.toLowerCase()}`}>{item.stage}</span></div><Fact label="Exact source" value={item.source_before} /><Fact label="Exact target" value={item.target_after} /><Fact label="Switch duration" value={item.switch_duration_ms == null ? "not reported" : `${item.switch_duration_ms.toFixed(1)} ms`} /><Fact label="Rollback duration" value={item.rollback_duration_ms == null ? "not exercised" : `${item.rollback_duration_ms.toFixed(1)} ms`} />{item.failure_code ? <div className="migration-blocker"><AlertTriangle size={14} />{item.failure_code}</div> : null}</article>)}</div> : null}
    {tab === "history" ? <div className="migration-timeline">{events.map((item) => <article key={item.id}><i /><div><span>{new Date(item.occurred_at).toLocaleString()} · {item.actor}</span><strong>{item.event_type.replaceAll("_", " ")}</strong><p>{item.reason}</p><code>{item.before_state ?? "new"} → {item.after_state ?? item.before_state}</code></div></article>)}</div> : null}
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
  const label = status === "attention" ? "Needs operator attention" : status === "historical" ? "Historical record · Read-only history" : "Current migration";
  return <article className="panel migration-card">
    {isQuickJumpTarget ? <span className="eyebrow">QUICK JUMP TARGET</span> : null}
    <div className="migration-title"><div><span className="eyebrow">{label}</span><span className="migration-class">{plan.environment} · {plan.migration_class}</span><h3>{plan.source_data_target} → {plan.target_shadow_target}</h3></div><span className={`status-chip ${plan.state.toLowerCase()}`}>{plan.state}</span></div>
    {status === "attention" ? <p className="migration-attention-message">Reconciliation required. Inspect the cutover journal and measured external truth through the registered adapter before recording a reconciliation result.</p> : null}
    <div className="migration-progress"><span style={{ width: `${percent}%` }} /></div>
    <div className="migration-eligibility"><Fact label="Progress" value={`${plan.completed_items}/${plan.total_expected_items} (${percent}%)`} /><Fact label="Checkpoint" value={plan.last_cursor ?? "not started"} /><Fact label="Validation snapshot" value={validSnapshot ? `generation ${validSnapshot.generation}` : validation ? "stale generation" : "not recorded"} /><Fact label="Technical cutover" value={status === "attention" ? "not proven pending reconciliation" : validSnapshot ? (validSnapshot.technical_cutover_eligible ? "eligible" : "blocked") : "not proven"} /><Fact label="Snapshot project promotion" value={status === "attention" ? (validSnapshot?.project_promotion_eligible ? "snapshot eligible; reconciliation required" : "not currently eligible") : plan.state === "READY_FOR_CUTOVER" && validSnapshot?.project_promotion_eligible ? "eligible" : validSnapshot?.project_promotion_eligible ? "snapshot eligible; current state not ready" : validSnapshot ? "not eligible" : "not proven"} /></div>
    {!validation ? <p className="migration-empty">Validation evidence not recorded.</p> : null}
    {validation && !validSnapshot ? <p className="migration-empty">Validation snapshot is for generation {validation.generation}; current plan generation is {plan.generation}.</p> : null}
    {validSnapshot?.blockers.map((blocker) => <div className="migration-blocker" key={blocker}><AlertTriangle size={14} />{blocker.replaceAll("_", " ").toLowerCase()}</div>)}
    <section className="migration-context" aria-label="Migration plan preview">
      <strong>Plan preview</strong>
      <div className="migration-eligibility"><Fact label="Project" value={short(plan.project_id)} /><Fact label="Project binding" value={short(plan.project_binding_id)} /><Fact label="Capability contract" value={short(plan.capability_contract_id)} /><Fact label="Source / target spaces" value={`${plan.source_space_ref} → ${plan.target_space_id}`} /><Fact label="Corpus revision" value={plan.corpus_revision} /><Fact label="Migration policy" value={plan.migration_policy_revision} /><Fact label="Lifecycle approval" value={short(plan.lifecycle_approval_id)} /><Fact label="Rollback target" value={plan.rollback_target_ref} /><Fact label="Rollback retention" value={`${plan.rollback_retention_days} days`} /></div>
    </section>
    <section className="migration-context" aria-label="Cutover and rollback context">
      <strong>Cutover and rollback</strong>
      {validCutover ? <>
        <div className="migration-eligibility"><Fact label="Latest cutover journal" value={`${validCutover.stage} · ${short(validCutover.id)}`} /><Fact label="Exact source / target" value={`${validCutover.source_before} → ${validCutover.target_after}`} /><Fact label="External state fingerprint" value={validCutover.external_state_fingerprint} /><Fact label="Cutover started" value={validCutover.started_at} /><Fact label="Cutover finished" value={validCutover.finished_at ?? "not recorded"} /><Fact label="Rollback duration" value={validCutover.rollback_duration_ms == null ? "not reported" : `${validCutover.rollback_duration_ms.toFixed(1)} ms`} /><Fact label="Health evidence" value={Object.keys(validCutover.health_evidence).length ? "recorded" : "not recorded"} /></div>
        {validCutover.failure_code ? <div className="migration-blocker"><AlertTriangle size={14} />{validCutover.failure_code}</div> : null}
      </> : cutover ? <p className="migration-empty">Latest cutover journal is from generation {cutover.generation}; current plan generation is {plan.generation}. This record is stale for the current plan.</p> : <p className="migration-empty">Cutover journal not recorded.</p>}
      {plan.state === "CUTOVER_COMMITTED" ? <p className="migration-current-cutover">Cutover is committed. The plan records rollback target {plan.rollback_target_ref} and a {plan.rollback_retention_days}-day retention policy. Confirm the current adapter snapshot and source health before any rollback.</p> : null}
      {plan.state === "ROLLED_BACK" ? <p className="migration-current-cutover">Rollback completed to the plan's recorded target {plan.rollback_target_ref}.</p> : null}
    </section>
    <div className="migration-identities"><code>adapter {plan.adapter.key}@{plan.adapter.version}</code><code>plan {plan.plan_fingerprint}</code><code>approval {plan.approval_fingerprint}</code><code>validation policy {plan.validation_policy_revision_id}</code></div>
    {status === "historical" ? <p className="migration-empty">Read-only history. No backfill actions are available for this migration.</p> : null}
    {status !== "historical" && mutate && action ? <div className="migration-actions">{["READY", "BACKFILL_PAUSED"].includes(plan.state) ? <button onClick={() => mutate(() => action(plan, "start"), "Background backfill explicitly started or resumed.")}><Play size={14} />Start/resume</button> : null}{plan.state === "BACKFILLING" ? <button onClick={() => mutate(() => action(plan, "pause"), "Backfill pause durably recorded.")}><Pause size={14} />Pause</button> : null}{cancellableStates.has(plan.state) ? <button onClick={() => mutate(() => action(plan, "cancel"), "Migration cancelled without deleting retained evidence.")}><XCircle size={14} />Cancel</button> : null}</div> : null}
  </article>;
}

function Fact({ label, value }: { label: string; value: string }) { return <div className="migration-fact"><span>{label}</span><strong>{value}</strong></div>; }
