import { SelectedModelReplacementPanel } from "./SelectedModelReplacementPanel";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api, operatorSessionDeadline, operatorSessionVersion } from "../lib/api";
import type { CapabilityDeployment, CapabilityExperiment, EvaluationSuite, ProjectWorkspaceData, SelectedComparison, SelectedComparisonCreate } from "../types";
import { formatDecimal, formatDateTime } from "../lib/format";

const terminal = new Set(["completed", "failed", "cancelled", "interrupted"]);
const message = (error: unknown) => error instanceof Error ? error.message : "Vergelijkingsaanvraag mislukt.";
const STATUS_LABELS: Record<string, string> = {
  queued: "In wachtrij", pending: "In afwachting", claimed: "Opgepakt", running: "Bezig", completed: "Klaar", failed: "Mislukt",
  cancelled: "Geannuleerd", cancel_requested: "Annulering aangevraagd", interrupted: "Onderbroken",
};
const OUTCOME_LABELS: Record<string, string> = {
  eligible: "geschikt", not_eligible: "niet geschikt", comparable: "vergelijkbaar", not_comparable: "niet vergelijkbaar",
};
const comparisonStatusLabel = (value: string) => STATUS_LABELS[value] ?? value.replaceAll("_", " ");
const comparisonOutcomeLabel = (value: string) => OUTCOME_LABELS[value] ?? value.replaceAll("_", " ");
const blank = { consumer: "", suite: "", route: "", currentIndex: "", candidateIndex: "", corpus: "", retrieval: "" };
function requestKey(): string {
  // randomUUID requires a secure context; the supported private HTTP console still has getRandomValues.
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function SelectedModelComparisonsPanel({ project, role }: { project: ProjectWorkspaceData; role: "viewer" | "operator" | "admin" }) {
  // The outer key fences project changes even when a caller reuses this component instance.
  return <ComparisonPanel key={`${project.id}:${operatorSessionVersion()}`} project={project} role={role} />;
}

function ComparisonPanel({ project, role }: { project: ProjectWorkspaceData; role: "viewer" | "operator" | "admin" }) {
  const [reviewId, setReviewId] = useState<string | null>(null);
  const [bindingId, setBindingId] = useState("");
  const [form, setForm] = useState(blank);
  const [suites, setSuites] = useState<EvaluationSuite[]>([]);
  const [deployments, setDeployments] = useState<CapabilityDeployment[]>([]);
  const [routes, setRoutes] = useState<CapabilityExperiment[]>([]);
  const [rows, setRows] = useState<SelectedComparison[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const alive = useRef(false);
  const epoch = useRef(operatorSessionVersion());
  const generation = useRef(0);
  const working = useRef(false);
  const retryKey = useRef<string | null>(null);
  const current = useCallback(() => alive.current && epoch.current === operatorSessionVersion(), []);
  const canWrite = role !== "viewer" && project.active;
  const bindings = project.requirements.filter((item) => item.capability === "rag.embedding@1" && !item.deprecated);
  const binding = bindings.find((item) => item.id === bindingId);
  const clients = project.clients.filter((item) => item.project_binding_id === bindingId && item.status === "active" && item.allowed_capabilities.includes("rag.embedding@1"));
  const stable = deployments.find((item) => item.id === binding?.deployment_id && item.production && item.status === "stable" && item.capability === "rag.embedding");
  const candidates = routes.filter((item) => item.status === "active" && item.capability === "rag.embedding" && item.contract_version === 1 && !item.deployment.production && item.deployment.status === "candidate");

  useEffect(() => {
    alive.current = true;
    let cancelled = false;
    void Promise.all([api.evaluationSuites(), api.capabilityDeployments(), api.capabilityExperiments()])
      .then(([nextSuites, nextDeployments, nextRoutes]) => {
        if (!cancelled && current()) { setSuites(nextSuites.filter((item) => item.project_id === project.id)); setDeployments(nextDeployments); setRoutes(nextRoutes); }
      }).catch((cause) => { if (!cancelled && current()) setError(message(cause)); })
      .finally(() => { if (!cancelled && current()) setLoading(false); });
    return () => { cancelled = true; alive.current = false; generation.current += 1; };
  }, [project.id, current]);

  const loadHistory = useCallback(async (id: string) => {
    const version = ++generation.current;
    setHistoryLoading(true);
    try {
      const page = await api.selectedComparisons(id);
      if (current() && version === generation.current) { setRows(page.items); setTotal(page.total); }
    } catch (cause) { if (current() && version === generation.current) setError(message(cause)); }
    finally { if (current() && version === generation.current) setHistoryLoading(false); }
  }, [current]);

  function selectBinding(id: string) {
    generation.current += 1; setReviewId(null); setBindingId(id); setRows([]); setTotal(0); setForm(blank); retryKey.current = null; setError(null); setNotice(null);
    if (id) void loadHistory(id); else setHistoryLoading(false);
  }
  function edit(key: keyof typeof blank, value: string) { setForm((previous) => ({ ...previous, [key]: value })); retryKey.current = null; setNotice(null); }

  async function run(action: () => Promise<unknown>, success: string) {
    if (!current() || !canWrite || working.current || Date.now() >= operatorSessionDeadline()) return;
    working.current = true; setBusy(true); setError(null); setNotice(null);
    try { await action(); if (current()) { setNotice(success); await loadHistory(bindingId); } }
    catch (cause) { if (current()) setError(message(cause)); }
    finally { working.current = false; if (current()) setBusy(false); }
  }
  function create(event: FormEvent) {
    event.preventDefault();
    const route = candidates.find((item) => item.id === form.route);
    if (!binding || !stable || !route || !clients.some((item) => item.id === form.consumer) || !suites.some((item) => item.latest_revision_id === form.suite)) return;
    if (!/^[0-9a-f]{64}$/.test(form.corpus) || !/^[0-9a-f]{64}$/.test(form.retrieval) || !form.currentIndex.trim() || !form.candidateIndex.trim()) return;
    retryKey.current ??= requestKey();
    const body: SelectedComparisonCreate = { project_binding_id: binding.id, consumer_client_id: form.consumer, suite_revision_id: form.suite,
      current_deployment_id: stable.id, candidate_deployment_id: route.capability_deployment_id, candidate_route_id: route.id,
      current_index_ref: form.currentIndex.trim(), candidate_index_ref: form.candidateIndex.trim(), corpus_sha256: form.corpus,
      retrieval_config_sha256: form.retrieval, idempotency_key: retryKey.current };
    void run(async () => { await api.createSelectedComparison(body); retryKey.current = null; }, "Vergelijkingsintentie opgeslagen. De aangewezen verbonden consument moet ze oppikken voordat de uitvoering start.");
  }
  return <section className="panel onboarding-panel" aria-label="Vergelijkingen van het gekozen model">
    <h2>Eén vervanging vergelijken</h2>
    <p>Gebruik de kleine, beoordeelde testset van dit project om het huidige model te vergelijken met één voorbereide kandidaat. Een opgeslagen intentie wacht op de aangewezen verbonden consument; ze start geen uitvoering en downloadt of promoveert geen model.</p>
    {error ? <p role="alert">{error}</p> : null}{notice ? <p role="status">{notice}</p> : null}
    {loading ? <p role="status">Keuzes voor de vergelijking laden…</p> : null}
    <label>Vergelijkingscapaciteit<select value={bindingId} disabled={busy} onChange={(event) => selectBinding(event.target.value)}><option value="">Kies een embeddingvereiste</option>{bindings.map((item) => <option key={item.id} value={item.id}>{item.capability} · {item.channel}</option>)}</select></label>
    {!bindings.length ? <p>Dit project heeft geen actieve embeddingvereiste.</p> : null}
    {binding ? <>
      <p>Huidig doel: {stable ? `${stable.capability}@${stable.contract_version} · uitrol ${stable.id}` : "Er is geen huidige stabiele uitrol beschikbaar."}</p>
      {canWrite ? <form className="onboarding-form" onSubmit={create}><fieldset disabled={busy || loading}><legend>Expliciete invoer voor de vergelijking</legend>
        <label>Aangewezen projectconsument<select required value={form.consumer} onChange={(event) => edit("consumer", event.target.value)}><option value="">Kies een verbonden client</option>{clients.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label>Evaluatieset van het project<select required value={form.suite} onChange={(event) => edit("suite", event.target.value)}><option value="">Kies een beoordeelde set</option>{suites.map((item) => <option key={item.id} value={item.latest_revision_id}>{item.name} · {item.latest_revision} · {item.case_count} cases</option>)}</select></label>
        <label>Kandidaat-experiment<select required value={form.route} onChange={(event) => edit("route", event.target.value)}><option value="">Kies een actieve kandidaat</option>{candidates.map((item) => <option key={item.id} value={item.id}>{item.route_key} · {item.purpose}</option>)}</select></label>
        <p>Indexverwijzingen wijzen de huidige en de kandidaat-retrievalindex aan die je project bijhoudt. SHA-256-waarden identificeren het exacte corpus en de retrievalconfiguratie; haal ze bij de consument op, niet uit modelnamen.</p>
        <label>Huidige indexverwijzing<input required maxLength={512} value={form.currentIndex} onChange={(event) => edit("currentIndex", event.target.value)} /></label>
        <label>Kandidaat-indexverwijzing<input required maxLength={512} value={form.candidateIndex} onChange={(event) => edit("candidateIndex", event.target.value)} /></label>
        <label>Corpus-SHA-256<input required pattern="[0-9a-f]{64}" maxLength={64} value={form.corpus} onChange={(event) => edit("corpus", event.target.value)} /></label>
        <label>Retrievalconfiguratie-SHA-256<input required pattern="[0-9a-f]{64}" maxLength={64} value={form.retrieval} onChange={(event) => edit("retrieval", event.target.value)} /></label>
        <button className="standalone-action" disabled={!stable || busy || !clients.length || !suites.length || !candidates.length}>Vergelijkingsintentie opslaan</button>
      </fieldset></form> : <p>Vergelijkingsgeschiedenis (alleen lezen).</p>}
      <div className="onboarding-actions"><button className="standalone-action" disabled={busy || historyLoading} onClick={() => { setError(null); void loadHistory(bindingId); }}>Vergelijkingen vernieuwen</button></div>
      {historyLoading ? <p role="status">Vergelijkingen laden…</p> : !rows.length ? <p>Geen vergelijkingsintenties voor deze vereiste.</p> : null}
      <p>{total} vergelijkingen · de laatste {rows.length} getoond</p>
      {rows.map((row) => <article key={row.id}><h3>{comparisonStatusLabel(row.status)}</h3><p>Aangemaakt {formatDateTime(row.created_at)} · {project.clients.find((item) => item.id === row.consumer_client_id)?.name ?? row.consumer_client_id}</p>
        <p>Huidig: {row.current_completed_cases}/{row.expected_cases} cases · Kandidaat: {row.candidate_completed_cases}/{row.expected_cases} cases</p>
        {row.status === "cancel_requested" ? <p>Annulering aangevraagd; de bevestiging van de consument is nog in behandeling. Dit bewijst niet dat de uitvoering gestopt is.</p> : null}
        {row.status === "interrupted" ? <p>De uitvoering werd onderbroken. Voltooiing is niet vastgesteld.</p> : null}
        {row.error_code ? <p>Geregistreerde fout: {row.error_code}</p> : null}
        {row.evaluation_summary ? <div aria-label="Uitkomst van de vergelijking">
          <p>Uitkomst: {comparisonOutcomeLabel(row.evaluation_summary.eligibility)} · {comparisonOutcomeLabel(row.evaluation_summary.comparability)}</p>
          <p>Kritieke regressies: {row.evaluation_summary.critical_regressions}</p>
          <ul>{Object.entries(row.evaluation_summary.metric_deltas).map(([metric, delta]) => <li key={metric}>{metric.replaceAll("_", " ")}: {delta >= 0 ? "+" : ""}{formatDecimal(delta, 4)}</li>)}</ul>
          <p>Deze geregistreerde uitkomst vervangt of promoveert het huidige model niet.</p>
        </div> : null}
        {row.status === "completed" ? <button className="standalone-action" onClick={() => setReviewId(row.id)}>Impact van de vervanging bekijken</button> : null}
        {row.evaluation_comparison_id ? <p>Geregistreerde evaluatie: <code>{row.evaluation_comparison_id}</code></p> : null}
        {canWrite && !terminal.has(row.status) && row.status !== "cancel_requested" ? <button className="standalone-action" disabled={busy} onClick={() => void run(() => api.cancelSelectedComparison(row.id, row.version), "Annuleringsantwoord geregistreerd. Controleer hieronder de gezaghebbende status.")}>Annulering aanvragen</button> : null}
      </article>)}
      {reviewId && rows.some((row) => row.id === reviewId && row.status === "completed") ? <SelectedModelReplacementPanel key={`${bindingId}:${reviewId}:${operatorSessionVersion()}`} comparisonId={reviewId} onClose={() => setReviewId(null)} /> : null}
    </> : null}
  </section>;
}
