import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, AudioLines, CheckCircle2, Clock3, RefreshCw } from "lucide-react";

import { api } from "../lib/api";
import type { CreativeAllocationState, CreativeResourceAllocation, CreativeResourceBinding, CreativeResourceReconcile, CreativeWorkload } from "../types";

const filters: Array<{ value: "" | CreativeAllocationState; label: string }> = [
  { value: "", label: "All states" },
  { value: "granted", label: "Active" },
  { value: "queued", label: "Queued" },
  { value: "uncertain", label: "Uncertain" },
  { value: "blocked", label: "Blocked" },
  { value: "released", label: "Released" },
];

function bytes(value: number): string { return `${(value / 1024 ** 3).toFixed(2)} GiB`; }
function date(value?: string | null): string { return value ? new Date(value).toLocaleString() : "—"; }
function hasGrantEvidence(allocation: CreativeResourceAllocation): boolean {
  return Boolean(allocation.accelerator_id && allocation.acquired_at);
}
function stateClass(value: string): string { return value.toLowerCase().replaceAll("_", "-"); }
const workloadLabels: Record<CreativeWorkload, string> = {
  image: "Image generation",
  video: "Video generation",
  chat: "Writing and planning",
  speech_generation: "Narration and dialogue",
  voice_clone: "Authorized voice cloning",
  music_generation: "Background music",
  sound_generation: "Ambience and sound effects",
  foley_generation: "Video-matched sound",
  transcription: "Speech transcription",
  audio_enhancement: "Audio cleanup",
  lip_sync: "Lip sync",
  lora_training: "LoRA training (background)",
};

function workloadLabel(workload: CreativeWorkload): string {
  return workloadLabels[workload];
}

export function CreativeResourcePanel({ token }: { token: string }) {
  return <CreativeResourceSession key={token} token={token} />;
}

function CreativeResourceSession({ token }: { token: string }) {
  const generation = useRef(0);
  const mounted = useRef(false);
  const [rows, setRows] = useState<CreativeResourceAllocation[]>([]);
  const [resources, setResources] = useState<CreativeResourceBinding[]>([]);
  const [total, setTotal] = useState(0);
  const [filter, setFilter] = useState<"" | CreativeAllocationState>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!token) return;
    const requestGeneration = ++generation.current;
    const current = () => mounted.current && generation.current === requestGeneration;
    setLoading(true); setError(null);
    try {
      const [allocations, bindings] = await Promise.allSettled([
        api.creativeResourceAllocations(token, filter),
        api.creativeResourceBindings(token),
      ]);
      if (!current()) return;
      if (allocations.status === "fulfilled") {
        setRows(allocations.value.items); setTotal(allocations.value.total);
      }
      if (bindings.status === "fulfilled") {
        setResources(bindings.value.items);
      }
      const failures = [allocations, bindings].filter((item) => item.status === "rejected") as PromiseRejectedResult[];
      if (failures.length) {
        const cause = failures[0].reason;
        setError(cause instanceof Error ? cause.message : "Creative resource information unavailable");
      }
    } finally { if (current()) setLoading(false); }
  }, [filter, token]);

  useEffect(() => {
    mounted.current = true;
    setRows([]); setResources([]); setTotal(0); setNotice(null);
    void refresh();
    return () => { mounted.current = false; generation.current++; };
  }, [refresh]);
  const counts = useMemo(() => rows.reduce<Record<string, number>>((result, row) => {
    result[row.state] = (result[row.state] ?? 0) + 1; return result;
  }, {}), [rows]);

  async function reconcile(id: string, body: CreativeResourceReconcile) {
    const requestGeneration = generation.current;
    const current = () => mounted.current && generation.current === requestGeneration;
    if (!current() || !token) return;
    setError(null); setNotice(null);
    try {
      await api.reconcileCreativeResourceAllocation(id, body, token);
      if (!current()) return;
      setNotice(body.action === "confirm_released" ? "The allocation was explicitly confirmed released." : rows.some((row) => row.allocation_id === id && hasGrantEvidence(row)) ? "The uncertainty fence remains in place." : "The interrupted request remains under review.");
      await refresh();
    } catch (cause) { if (current()) setError(cause instanceof Error ? cause.message : "Reconciliation failed"); }
  }

  return <section className="creative-resource-panel">
    <div className="operations-section-title"><div><span className="eyebrow">SHARED CREATIVE CAPACITY</span><h2>Creative tools and active work</h2><p>See which exact model routes are ready for each project and which jobs currently reserve the shared GPU.</p></div><button onClick={() => void refresh()} disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Refreshing…" : "Refresh"}</button></div>
    {error ? <div className="error-banner" role="alert"><strong>Creative resource view incomplete</strong><span>{error}. Last known records remain visible.</span></div> : null}
    {notice ? <div className="lifecycle-notice" role="status"><CheckCircle2 size={16} />{notice}</div> : null}
    <ResourceInventory resources={resources} loading={loading} />
    <div className="operations-section-title creative-allocation-heading"><div><span className="eyebrow">LIVE RESERVATIONS</span><h3>Active and recent work</h3><p>Reservations prevent two large model jobs from claiming the same GPU memory.</p></div></div>
    <div className="creative-allocation-toolbar">
      <label>Allocation state<select aria-label="Allocation state" value={filter} onChange={(event) => setFilter(event.target.value as "" | CreativeAllocationState)}>{filters.map((item) => <option key={item.value || "all"} value={item.value}>{item.label}</option>)}</select></label>
      <span>{total} matching · {counts.granted ?? 0} active · {counts.queued ?? 0} queued · {counts.uncertain ?? 0} uncertain</span>
    </div>
    <div className="operations-grid creative-allocation-grid">
      {rows.length ? rows.map((row) => <AllocationCard key={row.allocation_id} allocation={row} onReconcile={reconcile} />) : <div className="state-card"><Clock3 size={18} />{loading ? "Loading allocations…" : "No allocations match this state."}</div>}
    </div>
  </section>;
}

function AllocationCard({ allocation, onReconcile }: { allocation: CreativeResourceAllocation; onReconcile: (id: string, body: CreativeResourceReconcile) => Promise<void> }) {
  return <article className="panel operation-card creative-allocation-card">
    <div><span className="eyebrow">{allocation.project_id} · {workloadLabel(allocation.workload)}</span><span className={`status-chip ${stateClass(allocation.state)}`}>{allocation.state}</span></div>
    <h3>{workloadLabel(allocation.workload)}</h3>
    <p><code>{allocation.resource_ref}</code> via {allocation.provider_resource_id}</p>
    <dl><dt>{hasGrantEvidence(allocation) ? "VRAM reservation" : "Requested VRAM"}</dt><dd>{bytes(allocation.required_vram_bytes)}</dd><dt>Priority</dt><dd>{allocation.priority}</dd><dt>Heartbeat</dt><dd>{date(allocation.heartbeat_at)}</dd><dt>Expires</dt><dd>{date(allocation.expires_at)}</dd><dt>Accelerator</dt><dd>{allocation.accelerator_id ?? "not assigned"}</dd><dt>Decision</dt><dd>{allocation.decision_code}</dd></dl>
    <div className="creative-required-actions"><strong>Required actions</strong>{allocation.required_actions.length ? <ul>{allocation.required_actions.map((action) => <li key={action}>{action.replaceAll("_", " ")}</li>)}</ul> : <span>None</span>}</div>
    {allocation.state === "blocked" ? <div className="state-card"><AlertTriangle size={17} />Blocked: {allocation.decision_code}</div> : null}
    {allocation.state === "uncertain" ? <ReconcileForm allocation={allocation} onReconcile={onReconcile} /> : null}
  </article>;
}

function ResourceInventory({ resources, loading }: { resources: CreativeResourceBinding[]; loading: boolean }) {
  const approved = resources.filter((resource) => resource.approved).length;
  const measured = resources.filter((resource) => resource.measurement_count > 0).length;
  return <section className="creative-resource-inventory" aria-labelledby="creative-resource-inventory-title">
    <div className="creative-resource-inventory-summary">
      <div><AudioLines size={20} /><div><span className="eyebrow">PROJECT ROUTES</span><h3 id="creative-resource-inventory-title">Available creative tools</h3></div></div>
      <p><strong>{approved}</strong> ready · <strong>{resources.length - approved}</strong> disabled · <strong>{measured}</strong> measured on this hardware</p>
    </div>
    {resources.length ? <div className="operations-grid creative-resource-binding-grid">
      {resources.map((resource) => <article className="panel creative-resource-binding" key={resource.resource_id}>
        <div><span className="eyebrow">{resource.project_id}</span><span className={`status-chip ${resource.approved ? "stable" : "blocked"}`}>{resource.approved ? "Ready" : "Disabled"}</span></div>
        <h3>{workloadLabel(resource.workload)}</h3>
        <p>{resource.approved ? "This exact route may request shared capacity." : "New jobs cannot use this route."}</p>
        <dl><dt>Reserved profile</dt><dd>{bytes(resource.configured_vram_bytes)}</dd><dt>Measured peak</dt><dd>{resource.measured_peak_vram_bytes ? bytes(resource.measured_peak_vram_bytes) : "Not measured yet"}</dd></dl>
        <details><summary>Technical route</summary><p><code>{resource.resource_ref}</code></p><p>Provider: <code>{resource.provider_resource_id}</code></p></details>
      </article>)}
    </div> : <div className="state-card"><Clock3 size={18} />{loading ? "Loading creative tools…" : "No model routes are registered. Install and qualify a provider before approving it here."}</div>}
  </section>;
}

function ReconcileForm({ allocation, onReconcile }: { allocation: CreativeResourceAllocation; onReconcile: (id: string, body: CreativeResourceReconcile) => Promise<void> }) {
  const [action, setAction] = useState<CreativeResourceReconcile["action"]>("keep_uncertain");
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true);
    try { await onReconcile(allocation.allocation_id, { action, reason: reason.trim() }); }
    finally { setBusy(false); }
  }
  return <form className="creative-reconcile" onSubmit={(event) => void submit(event)}>
    <strong>Reconcile uncertainty</strong>
    <p>{hasGrantEvidence(allocation) ? "Check the provider before removing this capacity fence. Expiry alone is not evidence that GPU work stopped." : "This interrupted request requires review. No grant is recorded; requested memory does not establish a reservation or prove that execution started. Check the provider before resolving it."}</p>
    <label>Observed provider state<select aria-label={`Observed provider state for ${allocation.resource_ref}`} value={action} onChange={(event) => { setAction(event.target.value as CreativeResourceReconcile["action"]); setConfirmed(false); }}><option value="keep_uncertain">Ownership still uncertain</option><option value="confirm_released">Provider confirmed idle / released</option></select></label>
    <label>Operator evidence<input aria-label={`Reconciliation reason for ${allocation.resource_ref}`} required minLength={8} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="What was checked, and where?" /></label>
    {action === "confirm_released" ? <label className="creative-reconcile-confirm"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />I verified the provider no longer owns this GPU work.</label> : null}
    <button type="submit" disabled={busy || reason.trim().length < 8 || (action === "confirm_released" && !confirmed)}>{busy ? "Recording…" : action === "confirm_released" ? "Confirm released" : hasGrantEvidence(allocation) ? "Keep fenced" : "Keep under review"}</button>
  </form>;
}
