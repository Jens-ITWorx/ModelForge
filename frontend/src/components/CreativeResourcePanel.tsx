import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, AudioLines, CheckCircle2, Clock3, RefreshCw } from "lucide-react";

import { api } from "../lib/api";
import type { CreativeAllocationState, CreativeResourceAllocation, CreativeResourceBinding, CreativeResourceReconcile, CreativeWorkload } from "../types";
import { formatDecimal, formatDateTime } from "../lib/format";

const filters: Array<{ value: "" | CreativeAllocationState; label: string }> = [
  { value: "", label: "Alle statussen" },
  { value: "granted", label: "Actief" },
  { value: "queued", label: "In wachtrij" },
  { value: "uncertain", label: "Onzeker" },
  { value: "blocked", label: "Geblokkeerd" },
  { value: "released", label: "Vrijgegeven" },
];

function bytes(value: number): string { return `${formatDecimal(value / 1024 ** 3, 2)} GiB`; }
function date(value?: string | null): string { return value ? formatDateTime(value) : "—"; }
function hasGrantEvidence(allocation: CreativeResourceAllocation): boolean {
  return Boolean(allocation.accelerator_id && allocation.acquired_at);
}
function stateClass(value: string): string { return value.toLowerCase().replaceAll("_", "-"); }
const stateLabels: Record<string, string> = { granted: "Actief", queued: "In wachtrij", uncertain: "Onzeker", blocked: "Geblokkeerd", released: "Vrijgegeven" };
const workloadLabels: Record<CreativeWorkload, string> = {
  image: "Beeldgeneratie",
  video: "Videogeneratie",
  chat: "Schrijven en plannen",
  speech_generation: "Vertelstem en dialoog",
  voice_clone: "Gemachtigde stemkloon",
  music_generation: "Achtergrondmuziek",
  sound_generation: "Sfeergeluid en geluidseffecten",
  foley_generation: "Geluid afgestemd op video",
  transcription: "Spraaktranscriptie",
  audio_enhancement: "Audio opschonen",
  lip_sync: "Lipsynchronisatie",
  lora_training: "LoRA-training (op de achtergrond)",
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
        setError(cause instanceof Error ? cause.message : "Informatie over creatieve tools niet beschikbaar");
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
      setNotice(body.action === "confirm_released" ? "De allocatie is expliciet als vrijgegeven bevestigd." : rows.some((row) => row.allocation_id === id && hasGrantEvidence(row)) ? "De onzekerheidsblokkade blijft van kracht." : "Het onderbroken verzoek blijft in beoordeling.");
      await refresh();
    } catch (cause) { if (current()) setError(cause instanceof Error ? cause.message : "Afstemmen mislukt"); }
  }

  return <section className="creative-resource-panel">
    <div className="operations-section-title"><div><span className="eyebrow">Gedeelde creatieve capaciteit</span><h2>Creatieve tools en actief werk</h2><p>Zie welke exacte modelroutes klaar zijn voor elk project en welke taken de gedeelde GPU nu reserveren.</p></div><button onClick={() => void refresh()} disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Vernieuwen…" : "Vernieuwen"}</button></div>
    {error ? <div className="error-banner" role="alert"><strong>Creatieve weergave onvolledig</strong><span>{error}. Laatst bekende gegevens blijven zichtbaar.</span></div> : null}
    {notice ? <div className="lifecycle-notice" role="status"><CheckCircle2 size={16} />{notice}</div> : null}
    <ResourceInventory resources={resources} loading={loading} />
    <div className="operations-section-title creative-allocation-heading"><div><span className="eyebrow">Live reserveringen</span><h3>Actief en recent werk</h3><p>Reserveringen voorkomen dat twee grote modeltaken hetzelfde GPU-geheugen claimen.</p></div></div>
    <div className="creative-allocation-toolbar">
      <label>Allocatiestatus<select aria-label="Allocatiestatus" value={filter} onChange={(event) => setFilter(event.target.value as "" | CreativeAllocationState)}>{filters.map((item) => <option key={item.value || "all"} value={item.value}>{item.label}</option>)}</select></label>
      <span>{total} passend · {counts.granted ?? 0} actief · {counts.queued ?? 0} in wachtrij · {counts.uncertain ?? 0} onzeker</span>
    </div>
    <div className="operations-grid creative-allocation-grid">
      {rows.length ? rows.map((row) => <AllocationCard key={row.allocation_id} allocation={row} onReconcile={reconcile} />) : <div className="state-card"><Clock3 size={18} />{loading ? "Allocaties laden…" : "Geen allocaties met deze status."}</div>}
    </div>
  </section>;
}

function AllocationCard({ allocation, onReconcile }: { allocation: CreativeResourceAllocation; onReconcile: (id: string, body: CreativeResourceReconcile) => Promise<void> }) {
  return <article className="panel operation-card creative-allocation-card">
    <div><span className="eyebrow">{allocation.project_id} · {workloadLabel(allocation.workload)}</span><span className={`status-chip ${stateClass(allocation.state)}`}>{stateLabels[allocation.state] ?? allocation.state}</span></div>
    <h3>{workloadLabel(allocation.workload)}</h3>
    <p><code>{allocation.resource_ref}</code> via {allocation.provider_resource_id}</p>
    <dl><dt>{hasGrantEvidence(allocation) ? "VRAM-reservering" : "Gevraagd VRAM"}</dt><dd>{bytes(allocation.required_vram_bytes)}</dd><dt>Prioriteit</dt><dd>{allocation.priority}</dd><dt>Heartbeat</dt><dd>{date(allocation.heartbeat_at)}</dd><dt>Verloopt</dt><dd>{date(allocation.expires_at)}</dd><dt>Accelerator</dt><dd>{allocation.accelerator_id ?? "niet toegewezen"}</dd><dt>Beslissing</dt><dd>{allocation.decision_code}</dd></dl>
    <div className="creative-required-actions"><strong>Vereiste acties</strong>{allocation.required_actions.length ? <ul>{allocation.required_actions.map((action) => <li key={action}>{action.replaceAll("_", " ")}</li>)}</ul> : <span>Geen</span>}</div>
    {allocation.state === "blocked" ? <div className="state-card"><AlertTriangle size={17} />Geblokkeerd: {allocation.decision_code}</div> : null}
    {allocation.state === "uncertain" ? <ReconcileForm allocation={allocation} onReconcile={onReconcile} /> : null}
  </article>;
}

function ResourceInventory({ resources, loading }: { resources: CreativeResourceBinding[]; loading: boolean }) {
  const approved = resources.filter((resource) => resource.approved).length;
  const measured = resources.filter((resource) => resource.measurement_count > 0).length;
  return <section className="creative-resource-inventory" aria-labelledby="creative-resource-inventory-title">
    <div className="creative-resource-inventory-summary">
      <div><AudioLines size={20} /><div><span className="eyebrow">Projectroutes</span><h3 id="creative-resource-inventory-title">Beschikbare creatieve tools</h3></div></div>
      <p><strong>{approved}</strong> klaar · <strong>{resources.length - approved}</strong> uitgeschakeld · <strong>{measured}</strong> gemeten op deze hardware</p>
    </div>
    {resources.length ? <div className="operations-grid creative-resource-binding-grid">
      {resources.map((resource) => <article className="panel creative-resource-binding" key={resource.resource_id}>
        <div><span className="eyebrow">{resource.project_id}</span><span className={`status-chip ${resource.approved ? "stable" : "blocked"}`}>{resource.approved ? "Klaar" : "Uitgeschakeld"}</span></div>
        <h3>{workloadLabel(resource.workload)}</h3>
        <p>{resource.approved ? "Deze exacte route mag gedeelde capaciteit aanvragen." : "Nieuwe taken kunnen deze route niet gebruiken."}</p>
        <dl><dt>Gereserveerd profiel</dt><dd>{bytes(resource.configured_vram_bytes)}</dd><dt>Gemeten piek</dt><dd>{resource.measured_peak_vram_bytes ? bytes(resource.measured_peak_vram_bytes) : "Nog niet gemeten"}</dd></dl>
        <details><summary>Technische route</summary><p><code>{resource.resource_ref}</code></p><p>Provider: <code>{resource.provider_resource_id}</code></p></details>
      </article>)}
    </div> : <div className="state-card"><Clock3 size={18} />{loading ? "Creatieve tools laden…" : "Er zijn geen modelroutes geregistreerd. Installeer en kwalificeer een provider voordat je die hier goedkeurt."}</div>}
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
    <strong>Onzekerheid afstemmen</strong>
    <p>{hasGrantEvidence(allocation) ? "Controleer de provider voordat je deze capaciteitsblokkade opheft. Een verlopen reservering bewijst niet dat het GPU-werk is gestopt." : "Dit onderbroken verzoek moet worden beoordeeld. Er is geen toekenning geregistreerd; gevraagd geheugen is geen reservering en bewijst niet dat de uitvoering is gestart. Controleer de provider voordat je het afhandelt."}</p>
    <label>Waargenomen providerstatus<select aria-label={`Waargenomen providerstatus voor ${allocation.resource_ref}`} value={action} onChange={(event) => { setAction(event.target.value as CreativeResourceReconcile["action"]); setConfirmed(false); }}><option value="keep_uncertain">Eigenaarschap nog onzeker</option><option value="confirm_released">Provider bevestigd inactief / vrijgegeven</option></select></label>
    <label>Bewijs van de operator<input aria-label={`Reden van afstemming voor ${allocation.resource_ref}`} required minLength={8} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Wat is gecontroleerd, en waar?" /></label>
    {action === "confirm_released" ? <label className="creative-reconcile-confirm"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />Ik heb gecontroleerd dat de provider dit GPU-werk niet meer bezit.</label> : null}
    <button type="submit" disabled={busy || reason.trim().length < 8 || (action === "confirm_released" && !confirmed)}>{busy ? "Vastleggen…" : action === "confirm_released" ? "Vrijgave bevestigen" : hasGrantEvidence(allocation) ? "Blokkade behouden" : "In beoordeling houden"}</button>
  </form>;
}
