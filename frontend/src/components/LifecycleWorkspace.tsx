import { FormEvent, useEffect, useMemo, useState } from "react";
import { Archive, CheckCircle2, Clock3, GitPullRequest, History, LockKeyhole, RefreshCw, RotateCcw, ShieldAlert, Trash2 } from "lucide-react";

import { api, operatorCredentialReference } from "../lib/api";
import { TabList, TabPanel } from "./TabList";
import type { CleanupPlan, LifecycleApproval, LifecycleEvent, LifecycleOperation, LifecyclePolicy, LifecycleSubject, PromotionPlan, RetentionPolicy } from "../types";

type Tab = "approvals" | "plans" | "canaries" | "rollbacks" | "deprecations" | "retention" | "cleanup" | "history";
const tabs: Array<{ key: Tab; label: string }> = [
  { key: "approvals", label: "Approvals" }, { key: "plans", label: "Promotion Plans" },
  { key: "canaries", label: "Canaries" }, { key: "rollbacks", label: "Rollbacks" },
  { key: "deprecations", label: "Deprecations" }, { key: "retention", label: "Retention" },
  { key: "cleanup", label: "Cleanup" }, { key: "history", label: "History" },
];

interface LifecycleData {
  policies: LifecyclePolicy[]; subjects: LifecycleSubject[]; approvals: LifecycleApproval[];
  plans: PromotionPlan[]; operations: LifecycleOperation[]; retention: RetentionPolicy[];
  cleanup: CleanupPlan[]; events: LifecycleEvent[];
}
const emptyData: LifecycleData = { policies: [], subjects: [], approvals: [], plans: [], operations: [], retention: [], cleanup: [], events: [] };

function explainBlocker(code: string): string {
  const messages: Record<string, string> = {
    REQUIRED_EXTERNAL_VALIDATION_NOT_SATISFIED: "Owner-photo or equivalent external production validation is deferred.",
    PROJECT_PRODUCTION_VALIDATION_NOT_SATISFIED: "Required project production validation has not been satisfied.",
    PROJECT_PRODUCTION_FIT_NOT_ELIGIBLE: "Project-specific evidence does not support production use.",
    MISSING_PRODUCTION_EXECUTION_APPROVAL: "No exact production-approved deployment evidence exists.",
    MISSING_EVALUATION_RUNS: "No completed production evaluation run is attached.",
    SECURITY_NOT_APPROVED: "Supply-chain security evidence is not production-approved.",
    LICENSE_NOT_APPROVED: "License evidence is not production-approved.",
    CRITICAL_PROJECT_REGRESSION: "A critical project regression blocks aggregate-score override.",
    SCHEDULER_NOT_READY: "Current scheduler evidence cannot safely place the candidate.",
  };
  return messages[code] ?? code.replaceAll("_", " ").toLowerCase();
}
function short(value?: string | null): string { return value ? `${value.slice(0, 12)}${value.length > 12 ? "…" : ""}` : "—"; }
function date(value?: string | null): string { return value ? new Date(value).toLocaleString() : "—"; }
function bytes(value: number): string { return value < 1024 ** 2 ? `${(value / 1024).toFixed(1)} KiB` : `${(value / 1024 ** 3).toFixed(2)} GiB`; }

export function LifecycleWorkspace() {
  const sessionCredential = operatorCredentialReference();
  const [tab, setTab] = useState<Tab>("approvals");
  const [token, setToken] = useState(sessionCredential ?? ""); const [data, setData] = useState<LifecycleData>(emptyData);
  const [loading, setLoading] = useState(false); const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function refresh() {
    if (!token) return; setLoading(true); setError(null);
    try {
      const [policies, subjects, approvals, plans, operations, retention, cleanup, events] = await Promise.all([
        api.lifecyclePolicies(token), api.lifecycleSubjects(token), api.lifecycleApprovals(token),
        api.lifecyclePlans(token), api.lifecycleOperations(token), api.lifecycleRetentionPolicies(token),
        api.lifecycleCleanupPlans(token), api.lifecycleEvents(token),
      ]);
      setData({ policies, subjects, approvals, plans, operations, retention, cleanup, events });
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Lifecycle state unavailable"); }
    finally { setLoading(false); }
  }
  async function mutate(action: () => Promise<unknown>, success: string) {
    setError(null); setNotice(null);
    try { await action(); setNotice(success); await refresh(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Lifecycle operation failed"); }
  }

  useEffect(() => { if (sessionCredential) void refresh(); }, [sessionCredential]);

  const canaries = data.operations.filter((item) => item.canary);
  return <div className="lifecycle-stack">
    {!sessionCredential ? <form className="panel lifecycle-boundary" onSubmit={(event) => { event.preventDefault(); void refresh(); }}><LockKeyhole size={25} /><div><span className="eyebrow">M12 · PRODUCTION CHANGE CONTROL</span><h2>Evidence before authority, plan before execution</h2><p>The credential stays in memory. Requester, approver and executor remain distinct in every journaled operation.</p></div><label htmlFor="lifecycle-operator-key">Operator API key</label><input id="lifecycle-operator-key" name="operator-api-key" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" /><button type="submit" disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Loading…" : "Load lifecycle"}</button></form> : null}
    {error ? <div className="error-banner"><strong>Lifecycle action denied</strong><span>{error}</span></div> : null}
    {notice ? <div className="lifecycle-notice"><CheckCircle2 size={16} />{notice}</div> : null}
    <TabList idPrefix="lifecycle" label="Lifecycle views" className="lifecycle-tabs" tabs={tabs} active={tab} onSelect={setTab} />
    <TabPanel idPrefix="lifecycle" active={tab}>
      {tab === "approvals" ? <Approvals policies={data.policies} approvals={data.approvals} token={token} mutate={mutate} /> : null}
      {tab === "plans" ? <Plans plans={data.plans} subjects={data.subjects} token={token} mutate={mutate} /> : null}
      {tab === "canaries" ? <Canaries operations={canaries} /> : null}
      {tab === "rollbacks" ? <Rollbacks operations={data.operations} token={token} mutate={mutate} /> : null}
      {tab === "deprecations" ? <Deprecations subjects={data.subjects} plans={data.plans} /> : null}
      {tab === "retention" ? <Retention policies={data.retention} plans={data.plans} /> : null}
      {tab === "cleanup" ? <Cleanup plans={data.cleanup} token={token} mutate={mutate} /> : null}
      {tab === "history" ? <Timeline events={data.events} /> : null}
    </TabPanel>
  </div>;
}

function Approvals({ policies, approvals, token, mutate }: { policies: LifecyclePolicy[]; approvals: LifecycleApproval[]; token: string; mutate: (action: () => Promise<unknown>, success: string) => Promise<void> }) {
  const [show, setShow] = useState(false); const [policy, setPolicy] = useState("project-production");
  const [targetType, setTargetType] = useState("CAPABILITY"); const [targetRef, setTargetRef] = useState("vision.embedding@1");
  const [evidence, setEvidence] = useState('{"production_validation":"DEFERRED_EXTERNAL_VALIDATION","project_fit":"REQUIRES_MORE_EVIDENCE"}');
  async function submit(event: FormEvent) { event.preventDefault(); const bundle = JSON.parse(evidence) as object; await mutate(() => api.createLifecycleApproval({ policy_key: policy, target_type: targetType, target_ref: targetRef, environment: policy === "lab-promotion" ? "LAB" : "PRODUCTION", requested_transition: policy === "lab-promotion" ? "LAB_STABLE" : "STABLE", evidence: bundle, requested_by: "operator-ui", reason: "Explicit lifecycle request created from reviewed evidence in the operator workspace" }, token), "Approval request journaled; no deployment was changed."); }
  return <>
    <div className="lifecycle-toolbar"><span>{approvals.length} evidence-bound requests · {policies.filter((item) => item.active).length} active policy revisions</span><button onClick={() => setShow((value) => !value)}><GitPullRequest size={15} />New approval request</button></div>
    {show ? <form className="panel lifecycle-form" onSubmit={submit}><h3>Request exact transition approval</h3><label>Policy<select value={policy} onChange={(event) => setPolicy(event.target.value)}>{policies.filter((item) => item.active).map((item) => <option key={item.id} value={item.key}>{item.key} · revision {item.revision}</option>)}</select></label><label>Target type<select value={targetType} onChange={(event) => setTargetType(event.target.value)}><option>CAPABILITY</option><option>CAPABILITY_DEPLOYMENT</option><option>PROJECT_BINDING</option><option>LAB_REHEARSAL</option></select></label><label>Target reference<input value={targetRef} onChange={(event) => setTargetRef(event.target.value)} /></label><label className="wide">Exact evidence bundle (IDs and typed states)<textarea value={evidence} onChange={(event) => setEvidence(event.target.value)} /></label><button disabled={!token}>Create request only</button></form> : null}
    <div className="lifecycle-grid">{approvals.map((item) => <ApprovalCard key={item.id} item={item} token={token} mutate={mutate} />)}</div>
  </>;
}

function ApprovalCard({ item, token, mutate }: { item: LifecycleApproval; token: string; mutate: (action: () => Promise<unknown>, success: string) => Promise<void> }) {
  const declared = item.evidence_snapshot.declared;
  const decide = (action: "approve" | "reject" | "revoke") => mutate(() => api.decideLifecycleApproval(item.id, action, { actor: "operator-ui", reason: `${action} decision after review of exact evidence snapshot` }, token), `Approval ${action} decision recorded.`);
  return <article className={`panel lifecycle-card ${item.status.toLowerCase()}`}><div className="lifecycle-title"><div><span className="eyebrow">{item.policy_key} · REVISION {item.policy_revision}</span><h3>{item.target_ref}</h3><code>{item.target_type} · {item.requested_transition}</code></div><span className={`status-chip ${item.status.toLowerCase()}`}>{item.status}</span></div>
    <div className="evidence-matrix"><Fact label="ArtifactSet" value={String(declared.artifact_set_id ?? "missing")} /><Fact label="ModelRevision" value={String(declared.model_revision_id ?? "missing")} /><Fact label="Security / license" value={`${String(declared.security ?? "unknown")} / ${String(declared.license ?? "unknown")}`} /><Fact label="Runtime probe" value={String(declared.runtime_probe_id ?? "missing")} /><Fact label="Evaluation" value={String(declared.evaluation ?? "not evaluated")} /><Fact label="Engineering" value={String(declared.engineering_integration ?? "unknown")} /><Fact label="Platform" value={String(declared.platform_readiness ?? "unknown")} /><Fact label="Project fit" value={String(declared.project_fit ?? "unknown")} /><Fact label="Production validation" value={String(declared.production_validation ?? "required")} /><Fact label="Scheduler" value={String(declared.scheduler_readiness ?? "unknown")} /><Fact label="Rollback target" value={String(declared.rollback_target_ref ?? "missing")} /></div>
    {item.blockers.length ? <div className="blocker-list"><ShieldAlert size={17} /><div><strong>Production promotion blocked</strong>{item.blockers.map((blocker) => <p key={blocker}><code>{blocker}</code><span>{explainBlocker(blocker)}</span></p>)}</div></div> : <div className="eligible-note"><CheckCircle2 size={15} />No policy blockers; an explicit approver decision is still required.</div>}
    <details><summary>Immutable evidence fingerprint and snapshot</summary><code>{item.evidence_fingerprint}</code><pre>{JSON.stringify(item.evidence_snapshot, null, 2)}</pre></details>
    <div className="lifecycle-actions">{item.status === "PENDING" ? <><button onClick={() => decide("approve")}>Approve evidence</button><button className="danger" onClick={() => decide("reject")}>Reject</button></> : null}{item.status === "APPROVED" ? <button className="danger" onClick={() => decide("revoke")}>Revoke approval</button> : null}</div>
  </article>;
}

function Plans({ plans, subjects, token, mutate }: { plans: PromotionPlan[]; subjects: LifecycleSubject[]; token: string; mutate: (action: () => Promise<unknown>, success: string) => Promise<void> }) {
  const [body, setBody] = useState('{"approval_request_id":"","subject_id":"","desired_state":"LAB_STABLE","migration_class":"behavioral","rollback_target_ref":"lab-previous-stable","project_consumers":[],"affected_identities":{},"canary_strategy":{"mode":"REQUEST","traffic_percent":0,"target_request_count":3,"max_error_rate":0,"max_latency_p95_ms":2000},"health_gates":{"worker":"healthy","scheduler":"ready"},"automatic_abort_conditions":["HEALTH_FAILURE","ERROR_THRESHOLD","LATENCY_THRESHOLD","CAPACITY_FAILURE"],"created_by":"operator-ui"}');
  const create = (event: FormEvent) => { event.preventDefault(); return mutate(() => api.createLifecyclePlan(JSON.parse(body), token), "Promotion plan created without execution."); };
  return <><form className="panel lifecycle-json-form" onSubmit={create}><div><span className="eyebrow">PLAN, NOT EXECUTION</span><h3>Impact and rollback preview</h3><p>Use exact approval and subject IDs. An approved plan becomes immutable; changes require a new plan.</p></div><textarea aria-label="Promotion plan JSON" value={body} onChange={(event) => setBody(event.target.value)} /><button disabled={!token}>Create draft plan</button></form><div className="lifecycle-grid">{plans.map((plan) => { const subject = subjects.find((item) => item.id === plan.subject_id); return <article className="panel lifecycle-card" key={plan.id}><div className="lifecycle-title"><div><span className="eyebrow">{plan.migration_class}</span><h3>{subject?.target_ref ?? short(plan.subject_id)}</h3><code>{plan.current_state} → {plan.desired_state}</code></div><span className={`status-chip ${plan.status.toLowerCase()}`}>{plan.status}</span></div><div className="promotion-preview"><Fact label="Exact candidate" value={plan.candidate_deployment_id ?? "logical transition"} /><Fact label="Rollback target" value={plan.rollback_target_ref} /><Fact label="Consumers" value={plan.project_consumers.join(", ") || "none"} /><Fact label="Retention" value="Previous state retained by active policy" /></div><details open><summary>Blast radius</summary><pre>{JSON.stringify(plan.impact_analysis, null, 2)}</pre></details><div className="lifecycle-actions">{plan.status === "DRAFT" ? <button onClick={() => mutate(() => api.approveLifecyclePlan(plan.id, { actor: "operator-ui", reason: "Impact, canary, abort and rollback details reviewed" }, token), "Plan approved and frozen.")}>Approve and freeze</button> : null}{plan.status === "APPROVED" ? <button onClick={() => mutate(() => api.executeLifecyclePlan(plan.id, { executor: "operator-ui", idempotency_key: `ui-${plan.id}`, expected_subject_version: subject?.version ?? 1 }, token), "Lifecycle execution journal started.")}>Execute approved plan</button> : null}</div></article>; })}</div></>;
}

function Canaries({ operations }: { operations: LifecycleOperation[] }) {
  return <div className="lifecycle-grid">{operations.map((item) => <article className="panel lifecycle-card" key={item.id}>
    <div className="lifecycle-title"><div><span className="eyebrow">{item.canary?.mode} CANARY</span><h3>{item.canary?.status}</h3><code>{short(item.id)}</code></div><span className={`status-chip ${(item.canary?.status ?? "").toLowerCase()}`}>{item.stage}</span></div>
    <div className="canary-metrics">
      <Fact label="Recorded requests" value={`${item.canary?.request_count ?? "unknown"} / ${item.canary?.target_request_count ?? "unknown"}`} />
      <Fact label="Recorded errors" value={String(item.canary?.error_count ?? "unknown")} />
      <Fact label="Recorded p95" value={item.canary?.latency_p95_ms == null ? "unknown" : `${item.canary.latency_p95_ms} ms`} />
      <Fact label="Abort trigger" value={item.canary?.abort_trigger ?? "none recorded"} />
    </div>
    <p>Recorded observations are shown for inspection. Manual or rehearsal observations do not qualify production promotion.</p>
    {item.canary?.status === "RUNNING" || item.canary?.status === "READY_FOR_PROMOTION_REVIEW" ? <p role="status">Authoritative gateway evidence collection is pending. Production canary review remains blocked until measured evidence is available.</p> : null}
    <details><summary>Thresholds and capability scope</summary><pre>{JSON.stringify(item.canary?.thresholds, null, 2)}</pre></details>
  </article>)}</div>;
}

function Rollbacks({ operations, token, mutate }: { operations: LifecycleOperation[]; token: string; mutate: (action: () => Promise<unknown>, success: string) => Promise<void> }) {
  const [confirmed, setConfirmed] = useState<string | null>(null);
  return <div className="lifecycle-grid">{operations.map((item) => <article className="panel lifecycle-card" key={item.id}><div className="lifecycle-title"><div><span className="eyebrow">IMMUTABLE SNAPSHOT</span><h3>{item.stage}</h3><code>{item.id}</code></div><RotateCcw size={20} /></div><Fact label="Requester / approver / executor" value={`${item.requester} / ${item.approver} / ${item.executor}`} /><Fact label="Measured rollback" value={item.rollback_duration_ms == null ? "not performed" : `${item.rollback_duration_ms.toFixed(3)} ms`} />{confirmed === item.id ? <div className="confirm-action"><ShieldAlert size={16} /><span>Restore the exact prior snapshot?</span><button onClick={() => mutate(() => api.rollbackLifecycleOperation(item.id, { actor: "operator-ui", reason: "Explicit rollback after operator review of the immutable snapshot" }, token), "Rollback executed and measured.")}>Confirm rollback</button><button onClick={() => setConfirmed(null)}>Cancel</button></div> : <button className="standalone-action" onClick={() => setConfirmed(item.id)} disabled={item.stage === "ROLLED_BACK"}>Review rollback</button>}</article>)}</div>;
}

function Deprecations({ subjects, plans }: { subjects: LifecycleSubject[]; plans: PromotionPlan[] }) {
  const records = subjects.filter((item) => ["DRAINING", "DEPRECATED", "ARCHIVED"].includes(item.state) || plans.some((plan) => plan.subject_id === item.id && ["DRAINING", "DEPRECATED", "ARCHIVED"].includes(plan.desired_state)));
  return <div className="lifecycle-grid">{records.map((item) => <article className="panel lifecycle-card" key={item.id}><Archive size={20} /><span className="eyebrow">{item.environment}</span><h3>{item.target_ref}</h3><Fact label="Lifecycle state" value={item.state} /><Fact label="Superseded by" value={item.superseded_by_ref ?? "not declared"} /><p>Deprecation stops ordinary selection; archive retains identity, hashes, evidence and history. Physical removal remains a separate cleanup action.</p></article>)}</div>;
}

function Retention({ policies, plans }: { policies: RetentionPolicy[]; plans: PromotionPlan[] }) {
  return <><div className="lifecycle-grid">{policies.map((item) => <article className="panel lifecycle-card" key={item.id}><Clock3 size={20} /><span className="eyebrow">ACTIVE POLICY REVISION {item.revision}</span><h3>{item.key}</h3><Fact label="Minimum rollback retention" value={`${item.minimum_rollback_days} days`} /><code>{item.fingerprint}</code><pre>{JSON.stringify(item.requirements, null, 2)}</pre></article>)}</div><article className="panel"><span className="eyebrow">ROLLBACK TARGETS</span><div className="retention-list">{plans.filter((item) => ["COMMITTED", "ROLLED_BACK"].includes(item.status)).map((item) => <div key={item.id}><code>{item.rollback_target_ref}</code><span>retained after {item.status.toLowerCase()} plan {short(item.id)}</span></div>)}</div></article></>;
}

function Cleanup({ plans, token, mutate }: { plans: CleanupPlan[]; token: string; mutate: (action: () => Promise<unknown>, success: string) => Promise<void> }) {
  const [target, setTarget] = useState(""); const [type, setType] = useState("ARTIFACT_SET"); const [confirm, setConfirm] = useState<string | null>(null);
  const totals = useMemo(() => ({ now: plans.filter((item) => item.status === "READY").reduce((sum, item) => sum + item.reclaimable_bytes, 0), blocked: plans.filter((item) => item.status === "BLOCKED").reduce((sum, item) => sum + item.reclaimable_bytes, 0) }), [plans]);
  return <><div className="cleanup-summary"><Fact label="Reclaimable now" value={bytes(totals.now)} /><Fact label="Blocked / retained" value={bytes(totals.blocked)} /><Fact label="Execution default" value="dry-run only" /></div><form className="panel cleanup-form" onSubmit={(event) => { event.preventDefault(); void mutate(() => api.createLifecycleCleanupPlan({ target_type: type, target_ref: target, action: type === "ARTIFACT_SET" ? "ARCHIVE_METADATA" : "RECORD_LOCATION_REMOVAL", created_by: "operator-ui" }, token), "Dependency and retention dry-run created."); }}><Trash2 size={20} /><label>Object type<select value={type} onChange={(event) => setType(event.target.value)}><option>ARTIFACT_SET</option><option>ARTIFACT_LOCATION</option></select></label><label>Exact object ID<input value={target} onChange={(event) => setTarget(event.target.value)} /></label><button disabled={!target}>Run dependency dry-run</button></form><div className="lifecycle-grid">{plans.map((item) => <article className="panel lifecycle-card" key={item.id}><div className="lifecycle-title"><div><span className="eyebrow">{item.action}</span><h3>{short(item.target_ref)}</h3><code>{item.retention_state}</code></div><span className={`status-chip ${item.status.toLowerCase()}`}>{item.status}</span></div><Fact label="Reclaimable" value={bytes(item.reclaimable_bytes)} />{item.dependencies.map((dependency) => <div className={`dependency-row ${dependency.blocking ? "blocking" : ""}`} key={`${dependency.type}-${dependency.ref}`}><span>{dependency.blocking ? "Cannot delete" : "Observed"}: {dependency.type}</span><code>{short(dependency.ref)}</code></div>)}{confirm === item.id ? <div className="confirm-action"><ShieldAlert size={16} /><span>Dependencies will be rechecked. Confirm the typed storage action completed.</span><button onClick={() => mutate(() => api.executeLifecycleCleanupPlan(item.id, { executor: "operator-ui", confirm: true, physical_removal_confirmed: item.action === "RECORD_LOCATION_REMOVAL" }, token), "Cleanup record committed; provenance retained.")}>Confirm execution</button><button onClick={() => setConfirm(null)}>Cancel</button></div> : item.status === "READY" ? <button className="standalone-action" onClick={() => setConfirm(item.id)}>Review explicit execution</button> : null}</article>)}</div></>;
}

function Timeline({ events }: { events: LifecycleEvent[] }) { return <article className="panel lifecycle-timeline"><span className="eyebrow">APPEND-ONLY CHANGE HISTORY</span>{events.map((item) => <div key={item.id}><History size={15} /><time>{date(item.occurred_at)}</time><div><strong>{item.event_type}</strong><span>{item.object_type} · {item.object_ref}</span><p>{item.reason}</p><small>{item.actor_role}: {item.actor} · {item.from_state ?? "∅"} → {item.to_state ?? "∅"} · change {short(item.change_id)}</small></div></div>)}</article>; }
function Fact({ label, value }: { label: string; value: string }) { return <div className="lifecycle-fact"><span>{label}</span><strong title={value}>{value}</strong></div>; }
