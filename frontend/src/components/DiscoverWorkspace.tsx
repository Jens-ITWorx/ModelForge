import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { CheckCircle2, ChevronRight, Download, FileSearch, RefreshCw, Search, ShieldCheck, Sparkles } from "lucide-react";

import { api } from "../lib/api";
import { capabilityLabel, gateLabel, hardwareFitLabel, stateLabel } from "../lib/user-language";
import type { ModelChangeCase } from "../model-management-types";
import { ModelUpdatesPanel } from "./ModelUpdatesPanel";
import { formatDecimal, formatDateTime, formatNumber } from "../lib/format";
import type {
  ArtifactJob, ArtifactSet, DiscoveryAssessment, DiscoveryCandidate, DownloadPlan, ModelSummary,
  ModelUpdateNotice, StorageRoot, UpstreamSnapshot,
} from "../types";

function formatBytes(value?: number | null): string {
  if (value == null) return "onbekend";
  if (value < 1024 ** 2) return `${formatDecimal(value / 1024, 1)} KiB`;
  if (value < 1024 ** 3) return `${formatDecimal(value / 1024 ** 2, 1)} MiB`;
  return `${formatDecimal(value / 1024 ** 3, 2)} GiB`;
}
function Status({ value }: { value: string }) { return <span className={`registry-status ${value}`}>{stateLabel(value)}</span>; }
function changeIdFromHash(): string | null { return new URLSearchParams(window.location.hash.split("?", 2)[1] ?? "").get("change"); }
function assessmentGate(value: unknown): "clear" | "review" | "blocked" {
  const status = typeof value === "object" && value !== null && "status" in value ? String((value as { status?: unknown }).status ?? "") : String(value ?? "");
  const normalized = status.toLowerCase();
  if (["blocked", "failed", "rejected", "denied", "incompatible"].some((word) => normalized.includes(word))) return "blocked";
  if (["verified", "approved", "clear", "pass", "compatible"].some((word) => normalized.includes(word))) return "clear";
  return "review";
}

export function DiscoverWorkspace() {
  const [models, setModels] = useState<ModelSummary[]>([]);
  const [roots, setRoots] = useState<StorageRoot[]>([]);
  const [jobs, setJobs] = useState<ArtifactJob[]>([]);
  const [assessments, setAssessments] = useState<DiscoveryAssessment[]>([]);
  const [change, setChange] = useState<ModelChangeCase | null>(null);
  const [query, setQuery] = useState("");
  const [pipelineTag, setPipelineTag] = useState("");
  const [sort, setSort] = useState<"downloads" | "likes" | "last_modified">("downloads");
  const [results, setResults] = useState<DiscoveryCandidate[]>([]);
  const [snapshot, setSnapshot] = useState<UpstreamSnapshot | null>(null);
  const [resolvedRevisionId, setResolvedRevisionId] = useState<string | null>(null);
  const [sets, setSets] = useState<ArtifactSet[]>([]);
  const [selectedModel, setSelectedModel] = useState<string>("");
  const [selectedSet, setSelectedSet] = useState<string>("");
  const [selectedRoot, setSelectedRoot] = useState<string>("");
  const [requestedRevision, setRequestedRevision] = useState("main");
  const [reviewNotice, setReviewNotice] = useState<ModelUpdateNotice | null>(null);
  const generation = useRef(0);
  const pendingAcquisition = useRef<number | null>(null);
  const [plan, setPlan] = useState<DownloadPlan | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadState = useCallback(async () => {
    const caseId = changeIdFromHash();
    const [modelPage, storageRoots, artifactJobs, discoveryEvidence, changeCase] = await Promise.all([
      api.models("page=1&page_size=100&source_type=huggingface"), api.storageRoots(), api.artifactJobs(),
      api.discoveryAssessments().catch(() => []), caseId ? api.modelChange(caseId) : Promise.resolve(null),
    ]);
    setModels(modelPage.items); setRoots(storageRoots); setJobs(artifactJobs); setAssessments(discoveryEvidence); setChange(changeCase);
    setSelectedRoot((value) => value || storageRoots.find((root) => root.status === "ready")?.id || "");
    if (changeCase) {
      if (changeCase.candidate?.model_id) setSelectedModel(changeCase.candidate.model_id);
      if (!query) setQuery(`${capabilityLabel(changeCase.capability)} ${changeCase.project_name}`);
    }
  }, [query]);

  useEffect(() => { void loadState().catch((cause: unknown) => setError(cause instanceof Error ? cause.message : "Modelstatus kon niet geladen worden")); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { const interval = window.setInterval(() => { void api.artifactJobs().then(setJobs).catch(() => undefined); }, 3000); return () => window.clearInterval(interval); }, []);

  async function linkChangeCandidate(body: Record<string, unknown>) {
    if (!change) return null;
    const updated = await api.linkModelChangeCandidate(change.id, { expected_version: change.version, ...body });
    setChange(updated); return updated;
  }

  function invalidateSelection(clearSnapshot: boolean) {
    generation.current += 1; pendingAcquisition.current = null; setBusy(null); setError(null); setPlan(null); setReviewNotice(null);
    if (clearSnapshot) { setSnapshot(null); setResolvedRevisionId(null); setSets([]); setSelectedSet(""); }
  }
  function selectCandidate(id: string) { invalidateSelection(true); setSelectedModel(id); }
  function reviewUpdateCandidate(notice: ModelUpdateNotice) { invalidateSelection(true); setSelectedModel(notice.model_id); setRequestedRevision(notice.candidate_commit_sha); setReviewNotice(notice); }
  function beginAcquisition(action: string): number | null {
    if (pendingAcquisition.current !== null) return null;
    const current = ++generation.current; pendingAcquisition.current = current; setBusy(action); setError(null); return current;
  }
  function finishAcquisition(current: number) { if (generation.current !== current) return; pendingAcquisition.current = null; setBusy(null); }
  useEffect(() => () => { generation.current += 1; }, []);

  const root = roots.find((item) => item.id === selectedRoot);
  const artifactSet = sets.find((item) => item.id === selectedSet && item.revision_id === resolvedRevisionId);
  const currentAssessment = snapshot ? assessments.find((item) => item.repository_id === snapshot.repository_id && item.resolved_commit_sha === snapshot.resolved_commit_sha) ?? null : null;
  const currentPlan = plan && artifactSet && root && snapshot?.model_id === selectedModel
    && plan.artifact_set_id === artifactSet.id && plan.storage_root_id === root.id
    && plan.compute_node_id === root.compute_node_id && plan.resolved_commit_sha === snapshot.resolved_commit_sha
    && plan.repository_id === snapshot.repository_id ? plan : null;
  const activeJobs = useMemo(() => jobs.filter((job) => !["completed", "failed", "cancelled"].includes(job.status)), [jobs]);
  const selectedModelRecord = models.find((model) => model.id === selectedModel);

  async function search(event: FormEvent) {
    event.preventDefault(); if (!query.trim()) return; setBusy("search"); setError(null);
    try { setResults(await api.discoverySearch({ query: query.trim(), limit: 20, sort, pipeline_tag: pipelineTag || null })); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Zoeken bij Hugging Face is mislukt"); }
    finally { setBusy(null); }
  }

  async function registerCandidate(candidate: DiscoveryCandidate) {
    const selectionGeneration = generation.current; setBusy(`register-${candidate.repository_id}`); setError(null);
    try {
      const parts = candidate.repository_id.split("/");
      const key = candidate.repository_id.toLowerCase().replaceAll("/", "--").replace(/[^a-z0-9._-]+/g, "-").slice(0, 128);
      const created = await api.createModel({ key, display_name: parts.at(-1) ?? candidate.repository_id, source_type: "huggingface", upstream_provider: parts[0] ?? "unknown", upstream_source: candidate.repository_id, upstream_metadata: candidate.upstream_facts, local_metadata: {}, interpretation_metadata: { discovery_state: "discovered", approval: "not_evaluated" }, modalities: [], parameter_metadata: {}, license_metadata: { status: "unknown" }, lifecycle: "candidate" });
      if (change) await linkChangeCandidate({ candidate_model_id: created.id });
      await loadState();
      if (generation.current === selectionGeneration) selectCandidate(created.id);
      setResults((items) => items.map((item) => item.repository_id === candidate.repository_id ? { ...item, matched_model_id: created.id } : item));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Model toevoegen voor beoordeling is mislukt"); }
    finally { setBusy(null); }
  }

  async function refresh() {
    if (!selectedModel || !requestedRevision.trim()) return;
    const current = beginAcquisition("refresh"); if (current === null) return;
    setPlan(null); setSnapshot(null); setResolvedRevisionId(null); setSets([]); setSelectedSet("");
    try {
      const upstream = await api.refreshUpstream(selectedModel, requestedRevision.trim());
      if (generation.current !== current) return;
      if (upstream.model_id !== selectedModel) throw new Error("De ontvangen broninformatie hoort niet bij het gekozen model. Probeer opnieuw.");
      const revisions = await api.revisions(selectedModel);
      if (generation.current !== current) return;
      const exact = revisions.items.find((revision) => revision.model_id === selectedModel && revision.resolved_commit_sha === upstream.resolved_commit_sha);
      if (!exact) throw new Error("De exacte modelversie ontbreekt in de registratie. Controleer de bron opnieuw.");
      const artifactSets = await api.artifactSets(exact.id);
      if (generation.current !== current) return;
      if (artifactSets.some((item) => item.revision_id !== exact.id)) throw new Error("De beschikbare modelvarianten horen niet bij de vastgelegde versie.");
      const assessment = assessments.find((item) => item.repository_id === upstream.repository_id && item.resolved_commit_sha === upstream.resolved_commit_sha);
      if (change) await linkChangeCandidate({ candidate_model_id: selectedModel, candidate_revision_id: exact.id, ...(assessment ? { discovery_assessment_id: assessment.id } : {}) });
      setSnapshot(upstream); setResolvedRevisionId(exact.id); setSets(artifactSets); setSelectedSet(artifactSets.length === 1 ? artifactSets[0].id : "");
    } catch (cause) { if (generation.current === current) setError(cause instanceof Error ? cause.message : "Broncontrole is mislukt"); }
    finally { finishAcquisition(current); }
  }

  function matchesSelection(value: DownloadPlan): boolean {
    return Boolean(artifactSet && root && snapshot?.model_id === selectedModel && value.artifact_set_id === artifactSet.id && value.storage_root_id === root.id && value.compute_node_id === root.compute_node_id && value.resolved_commit_sha === snapshot.resolved_commit_sha && value.repository_id === snapshot.repository_id);
  }

  async function createPlan() {
    if (!artifactSet || !root || snapshot?.model_id !== selectedModel) return;
    const current = beginAcquisition("plan"); if (current === null) return; setPlan(null);
    try {
      const created = await api.createDownloadPlan({ artifact_set_id: artifactSet.id, compute_node_id: root.compute_node_id, storage_root_id: root.id, expires_in_seconds: 3600 });
      if (generation.current !== current) return;
      if (!matchesSelection(created)) throw new Error("De downloadvoorbereiding past niet bij je huidige keuze. Maak ze opnieuw.");
      if (change) await linkChangeCandidate({ candidate_artifact_set_id: artifactSet.id, download_plan_id: created.id, ...(currentAssessment ? { discovery_assessment_id: currentAssessment.id } : {}) });
      setPlan(created);
    } catch (cause) { if (generation.current === current) setError(cause instanceof Error ? cause.message : "Download voorbereiden is mislukt"); }
    finally { finishAcquisition(current); }
  }

  async function executePlan() {
    if (!currentPlan || !matchesSelection(currentPlan) || currentPlan.stale || currentPlan.status !== "ready") return;
    const current = beginAcquisition("execute"); if (current === null) return;
    try {
      const job = await api.executeDownloadPlan(currentPlan.id);
      if (change) await linkChangeCandidate({ candidate_artifact_set_id: currentPlan.artifact_set_id, download_plan_id: currentPlan.id, artifact_job_id: job.id });
      setJobs(await api.artifactJobs()); if (generation.current === current) setPlan(null);
    } catch (cause) { if (generation.current === current) setError(cause instanceof Error ? cause.message : "Download kon niet gestart worden"); }
    finally { finishAcquisition(current); }
  }

  async function approvePlan() {
    if (!currentPlan || !matchesSelection(currentPlan) || currentPlan.stale || currentPlan.status !== "planned") return;
    const current = beginAcquisition("approve"); if (current === null) return;
    try {
      const approved = await api.approveDownloadPlan(currentPlan.id);
      if (generation.current !== current) return;
      if (approved.id !== currentPlan.id || !matchesSelection(approved)) { setPlan(null); throw new Error("De goedgekeurde download past niet meer bij de gekozen versie. Maak een nieuwe voorbereiding."); }
      if (change) await linkChangeCandidate({ candidate_artifact_set_id: approved.artifact_set_id, download_plan_id: approved.id });
      setPlan(approved);
    } catch (cause) { if (generation.current === current) setError(cause instanceof Error ? cause.message : "Download goedkeuren is mislukt"); }
    finally { finishAcquisition(current); }
  }

  async function retryJob(id: string) {
    setBusy(`retry-${id}`); setError(null);
    try { await api.retryArtifactJob(id); setJobs(await api.artifactJobs()); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Download opnieuw proberen is mislukt"); }
    finally { setBusy(null); }
  }

  return <div className="discovery-stack simple-discovery">
    {change ? <section className="change-context-banner"><Sparkles size={18} /><div><span className="eyebrow">Modelwijziging</span><strong>{change.project_name} · {capabilityLabel(change.capability)}</strong><p>Je zoekt binnen één wijzigingsdossier. Alleen deze projecttaak kan aan de gekozen kandidaat worden gekoppeld.</p></div><button className="quiet-action" onClick={() => { window.location.hash = `#/changes/${change.id}`; }}>Terug naar dossier <ChevronRight size={14} /></button></section> : null}
    <ModelUpdatesPanel models={models} onReviewCandidate={reviewUpdateCandidate} />

    {error ? <div className="error-banner"><strong>Deze stap kon niet worden uitgevoerd</strong><span>{error}</span></div> : null}

    <section className="panel guided-workflow">
      <div className="simple-section-heading"><div><span className="eyebrow">Nieuw model</span><h2>{change ? `Een beter model voor ${change.project_name}` : "Een nieuw model zoeken en voorbereiden"}</h2><p>Zoeken of downloaden wijzigt nooit automatisch het model dat je projecten gebruiken. Een kandidaat wordt eerst gecontroleerd, getest en vergeleken.</p></div></div>
      <ol className="workflow-steps" aria-label="Stappen voor een nieuw model"><li className={results.length || selectedModel ? "done" : "active"}><span>1</span><div><strong>Zoeken</strong><small>Vind een mogelijk model</small></div></li><li className={snapshot ? "done" : selectedModel ? "active" : ""}><span>2</span><div><strong>Bron controleren</strong><small>Leg de exacte versie vast</small></div></li><li className={currentPlan || activeJobs.length ? "active" : ""}><span>3</span><div><strong>Downloaden voor test</strong><small>Maak het model lokaal beschikbaar</small></div></li></ol>
    </section>

    <section className="panel discovery-search simple-discovery-step">
      <div className="step-heading"><span>1</span><div><h2>Zoek een model</h2><p>Zoek op naam, organisatie of taak. Populariteit is alleen secundaire metadata en nooit kwaliteitsbewijs.</p></div></div>
      <form onSubmit={search} className="simple-search-form"><input aria-label="Model zoeken" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Bijvoorbeeld embeddingmodel voor ExampleRAG…" /><button disabled={!query.trim() || busy === "search"}><Search size={15} />{busy === "search" ? "Zoeken…" : "Zoeken"}</button></form>
      <details className="technical-details"><summary>Zoekfilters</summary><div className="advanced-search-filters"><label>Taak/pipeline<input aria-label="Pipeline filter" value={pipelineTag} onChange={(event) => setPipelineTag(event.target.value)} placeholder="optioneel" /></label><label>Sorteren op<select aria-label="Sorteren" value={sort} onChange={(event) => setSort(event.target.value as typeof sort)}><option value="downloads">Meest gedownload</option><option value="likes">Meest gewaardeerd</option><option value="last_modified">Recent gewijzigd</option></select></label></div></details>
      <div className="discovery-results simple-search-results">{results.map((item) => { const name = item.repository_id.split("/").at(-1) ?? item.repository_id; const provider = item.repository_id.split("/")[0] ?? "Onbekend"; return <article key={item.repository_id} className="search-result-card"><div><span className="eyebrow">{provider}</span><strong>{name}</strong><small>{item.pipeline_tag ?? "Algemeen model"}{item.library_name ? ` · ${item.library_name}` : ""}</small><p>{(typeof item.downloads === "number" ? formatNumber(item.downloads) : undefined) ?? "?"} downloads · {(typeof item.likes === "number" ? formatNumber(item.likes) : undefined) ?? "?"} likes <em>· geen kwaliteitsbewijs</em></p></div><div>{item.matched_model_id ? <button className="standalone-action" onClick={() => selectCandidate(String(item.matched_model_id))}>Verder met dit model <ChevronRight size={14} /></button> : <button className="standalone-action" onClick={() => void registerCandidate(item)} disabled={busy === `register-${item.repository_id}`}>{busy === `register-${item.repository_id}` ? "Toevoegen…" : "Toevoegen voor beoordeling"}</button>}<details className="technical-details"><summary>Technische zoekinformatie</summary><p><code>{item.repository_id}</code></p><p>Toegang: {item.access_state}</p><p>{item.tags.slice(0, 6).join(" · ") || "Geen tags gerapporteerd"}</p></details></div></article>; })}{!results.length ? <div className="simple-empty"><Search size={20} /><div><strong>Nog geen zoekresultaten</strong><p>Zoek hierboven naar een model of kies een gevonden update uit de update-inbox.</p></div></div> : null}</div>
    </section>

    <section className={`panel discovery-refresh simple-discovery-step ${selectedModel ? "ready" : "disabled-step"}`}>
      <div className="step-heading"><span>2</span><div><h2>Controleer de exacte bron</h2><p>ModelForge legt vast welke onveranderlijke versie je gaat beoordelen. Dit voorkomt dat een upstream model ongemerkt verandert.</p></div></div>
      <label>Model<select value={selectedModel} onChange={(event) => selectCandidate(event.target.value)}><option value="">Kies een model</option>{reviewNotice && !models.some((model) => model.id === reviewNotice.model_id) ? <option value={reviewNotice.model_id}>Model uit update-inbox</option> : null}{models.map((model) => <option key={model.id} value={model.id}>{model.display_name}</option>)}</select></label>
      <details className="technical-details"><summary>Welke upstream branch/tag controleren?</summary><label>Branch, tag of exacte commit<input value={requestedRevision} onChange={(event) => { invalidateSelection(true); setRequestedRevision(event.target.value); }} placeholder="main" /></label></details>
      {reviewNotice ? <p className="simple-explanation">Deze kandidaat kwam uit de update-inbox. Controleer nu de bron; er is nog niets gedownload en het actieve model is niet gewijzigd.</p> : null}
      <button className="standalone-action" onClick={() => void refresh()} disabled={!selectedModel || !requestedRevision.trim() || pendingAcquisition.current !== null}><RefreshCw size={15} className={busy === "refresh" ? "spin" : ""} />{busy === "refresh" ? "Controleren…" : "Bron controleren"}</button>
      {snapshot ? <div className="source-check-success"><CheckCircle2 size={19} /><div><strong>Exacte versie vastgelegd</strong><p>{selectedModelRecord?.display_name ?? snapshot.repository_id} · {snapshot.files.length} bronbestanden gevonden.</p></div><details className="technical-details"><summary>Exacte identiteit</summary><code>{snapshot.resolved_commit_sha}</code><p>Waargenomen {formatDateTime(snapshot.observed_at)} · toegang {snapshot.access_state}{snapshot.stale ? " · informatie verouderd" : ""}</p></details></div> : null}
    </section>

    <section className={`panel download-planner simple-discovery-step ${snapshot ? "ready" : "disabled-step"}`}>
      <div className="step-heading"><span>3</span><div><h2>Controleer fit en download voor een test</h2><p>Voor de download zie je opslagimpact en, wanneer assessmentbewijs beschikbaar is, hardware-, security- en licentiefit.</p></div></div>
      {snapshot ? <div className="planner-controls simple-planner-controls"><label>Modelvariant<select value={selectedSet} onChange={(event) => { invalidateSelection(false); setSelectedSet(event.target.value); }}><option value="">{sets.length ? "Kies een variant" : "Geen variant beschikbaar"}</option>{sets.map((item) => <option key={item.id} value={item.id}>{item.label} · {formatBytes(item.total_size_bytes)}</option>)}</select></label><button className="standalone-action" onClick={() => void createPlan()} disabled={!artifactSet || !root || pendingAcquisition.current !== null}><FileSearch size={15} />{busy === "plan" ? "Voorbereiden…" : "Download voorbereiden"}</button></div> : <p>Kies en controleer eerst een model bij stap 2.</p>}
      {artifactSet ? <div className="candidate-fit-summary"><div><HardDriveIcon /><span>Opslagimpact</span><strong>{formatBytes(artifactSet.total_size_bytes)}</strong></div><div><ShieldCheck size={15} /><span>Security</span><strong>{currentAssessment ? gateLabel(assessmentGate(currentAssessment.security_state)) : stateLabel(artifactSet.security_status)}</strong></div><div><ShieldCheck size={15} /><span>Licentie</span><strong>{currentAssessment ? gateLabel(assessmentGate(currentAssessment.license_state)) : stateLabel(artifactSet.license_status)}</strong></div><div><Sparkles size={15} /><span>Hardwarefit</span><strong>{currentAssessment ? hardwareFitLabel(String(currentAssessment.gpu_fit.fits ?? "unknown")) : "Nog niet beoordeeld"}</strong></div></div> : null}
      <details className="technical-details"><summary>Opslaglocatie</summary><label>Lokale opslag<select value={selectedRoot} onChange={(event) => { invalidateSelection(false); setSelectedRoot(event.target.value); }}>{roots.map((item) => <option key={item.id} value={item.id}>{item.name} · {stateLabel(item.status)} · {formatBytes(item.free_bytes)} vrij</option>)}</select></label></details>
      {artifactSet ? <div className="artifact-set-explain"><strong>{artifactSet.label}</strong><p>{artifactSet.selection_reason}</p><span>{artifactSet.file_count} bestanden · {formatBytes(artifactSet.total_size_bytes)}</span><details className="technical-details"><summary>Controle-status</summary><p>Compleetheid: {artifactSet.completeness} · security: {artifactSet.security_status} · licentie: {artifactSet.license_status}</p>{currentAssessment ? <p>Assessment <code>{currentAssessment.id}</code> · {currentAssessment.rationale}</p> : null}</details></div> : null}
      {currentPlan ? <div className="plan-review simple-plan-review"><div><Status value={currentPlan.stale ? "stale" : currentPlan.status} /><strong>{currentPlan.file_count} bestanden · {formatBytes(currentPlan.total_size_bytes)}</strong></div><p>{currentPlan.status === "planned" ? "De exacte download staat klaar voor jouw goedkeuring." : currentPlan.status === "ready" ? "De download is goedgekeurd en kan worden gestart." : "Bekijk de status voordat je verdergaat."}</p><details className="technical-details"><summary>Exacte bestanden en versie</summary><code>{currentPlan.resolved_commit_sha}</code><ul>{currentPlan.files.map((file) => <li key={file.path}><span>{file.path}</span><small>{file.file_format} · {formatBytes(file.size_bytes)}</small></li>)}</ul></details>{currentPlan.status === "planned" ? <button className="standalone-action" onClick={() => void approvePlan()} disabled={currentPlan.stale || pendingAcquisition.current !== null}>{pendingAcquisition.current !== null ? "Goedkeuren…" : "Download goedkeuren"}</button> : <button className="standalone-action" onClick={() => void executePlan()} disabled={currentPlan.status !== "ready" || currentPlan.stale || pendingAcquisition.current !== null}><Download size={15} />{pendingAcquisition.current !== null ? "Starten…" : "Model downloaden"}</button>}</div> : null}
    </section>

    <section className="panel artifact-jobs simple-downloads"><div className="panel-header"><div><span className="eyebrow">Downloads</span><h2>Downloadstatus</h2></div><span>{activeJobs.length ? `${activeJobs.length} bezig` : "Geen actieve downloads"}</span></div>{jobs.length ? jobs.map((job) => { const percent = job.total_bytes ? Math.min(100, Math.round(job.progress_bytes / job.total_bytes * 100)) : 0; return <article key={job.id}><div><Status value={job.status} /><strong>{percent}% · {formatBytes(job.progress_bytes)} / {formatBytes(job.total_bytes)}</strong><small>{job.error_message ?? (job.status === "completed" ? "Download voltooid" : job.current_file ?? "Wacht op rekennode")}</small></div><div className="job-progress"><span style={{ width: `${percent}%` }} /></div>{job.status === "failed" ? <button onClick={() => void retryJob(job.id)} disabled={busy === `retry-${job.id}`}>{busy === `retry-${job.id}` ? "Opnieuw proberen…" : "Opnieuw proberen"}</button> : !["completed", "cancelled"].includes(job.status) ? <button onClick={() => void api.cancelArtifactJob(job.id).then(loadState)}>Annuleren</button> : null}<details className="technical-details"><summary>Technische downloaddetails</summary><p>Taak <code>{job.id}</code></p><p>{job.promoted_relative_path ?? "Nog geen definitief opslagpad beschikbaar."}</p></details></article>; }) : <div className="simple-empty"><Download size={20} /><div><strong>Nog geen modeldownloads</strong><p>Een voorbereide kandidaat verschijnt hier zodra je de download start.</p></div></div>}</section>
  </div>;
}

function HardDriveIcon() { return <Download size={15} />; }
