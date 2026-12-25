import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Database, GitCompare, Layers3 } from "lucide-react";

import { api } from "../lib/api";
import type {
  DiscoveryAssessment, EmbeddingMigration, EvaluationCaseResult, EvaluationComparison, EvaluationRun,
  EvaluationSuite, ModelComparison, RerankingRun, RetrievalCandidatePool, RetrievalPipelineIdentity,
} from "../types";
import { formatDecimal } from "../lib/format";

type Tab = "suites" | "datasets" | "runs" | "comparisons" | "model comparisons" | "candidate pools" | "pipelines" | "reranking" | "discovery" | "cases" | "migrations";
const tabs: Tab[] = ["suites", "datasets", "runs", "comparisons", "model comparisons", "candidate pools", "pipelines", "reranking", "discovery", "cases", "migrations"];
const tabLabels: Record<Tab, string> = {
  suites: "suites", datasets: "datasets", runs: "runs", comparisons: "vergelijkingen", "model comparisons": "modelvergelijkingen",
  "candidate pools": "kandidaatpools", pipelines: "pipelines", reranking: "reranking", discovery: "ontdekking", cases: "cases", migrations: "migraties",
};
const statusWords: Record<string, string> = {
  completed: "voltooid", failed: "mislukt", running: "bezig", eligible: "in aanmerking", ineligible: "niet in aanmerking",
  not_eligible: "niet in aanmerking", comparable: "vergelijkbaar", not_comparable: "niet vergelijkbaar", current: "huidig",
  evaluated: "geëvalueerd", blocked: "geblokkeerd", unknown: "onbekend", ready_for_evaluation: "klaar voor evaluatie",
  discovery_security_blocked: "beveiliging geblokkeerd",
};
function statusText(value: string): string { return statusWords[value] ?? value.replaceAll("_", " "); }
function targetKindLabel(value: string): string { return value === "current" ? "huidig" : value; }

export function EvaluationWorkspace() {
  const [tab, setTab] = useState<Tab>("runs");
  const [suites, setSuites] = useState<EvaluationSuite[]>([]);
  const [runs, setRuns] = useState<EvaluationRun[]>([]);
  const [migrations, setMigrations] = useState<EmbeddingMigration[]>([]);
  const [comparisons, setComparisons] = useState<EvaluationComparison[]>([]);
  const [modelComparisons, setModelComparisons] = useState<ModelComparison[]>([]);
  const [candidatePools, setCandidatePools] = useState<RetrievalCandidatePool[]>([]);
  const [pipelines, setPipelines] = useState<RetrievalPipelineIdentity[]>([]);
  const [rerankingRuns, setRerankingRuns] = useState<RerankingRun[]>([]);
  const [discovery, setDiscovery] = useState<DiscoveryAssessment[]>([]);
  const [selectedRun, setSelectedRun] = useState<string | null>(null);
  const [cases, setCases] = useState<EvaluationCaseResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.evaluationSuites(), api.evaluationRuns(), api.embeddingMigrations(), api.evaluationComparisons(), api.modelComparisons(), api.retrievalCandidatePools(), api.retrievalPipelineIdentities(), api.rerankingRuns(), api.discoveryAssessments()])
      .then(([suiteData, runData, migrationData, comparisonData, modelComparisonData, poolData, pipelineData, rerankingData, discoveryData]) => {
        setSuites(suiteData); setRuns(runData); setMigrations(migrationData); setComparisons(comparisonData);
        setModelComparisons(modelComparisonData); setCandidatePools(poolData); setPipelines(pipelineData);
        setRerankingRuns(rerankingData); setDiscovery(discoveryData);
        setSelectedRun(runData[0]?.id ?? null);
      })
      .catch((cause: unknown) => setError(
        cause instanceof Error ? cause.message : "Evaluatiebewijs kon niet geladen worden",
      ))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!selectedRun || tab !== "cases") return;
    api.evaluationCases(selectedRun).then(setCases).catch((cause: unknown) => setError(
      cause instanceof Error ? cause.message : "Case-bewijs kon niet geladen worden",
    ));
  }, [selectedRun, tab]);

  if (loading) return <div className="state-card"><span className="state-spinner" />Evaluatiebewijs laden…</div>;
  return <div className="evaluation-stack">
    <article className="panel evaluation-boundary">
      <Layers3 size={24} /><div><span className="eyebrow">Projectspecifiek bewijs</span>
      <h2>Retrievalevaluatie</h2><p>Bewijs voor embeddings, reranking met vaste pool en ontdekking blijft gescheiden. Geschiktheid is bewijs, nooit een automatische cutover.</p></div>
    </article>
    {error ? <div className="error-banner"><strong>Bewijs niet beschikbaar</strong><span>{error}</span></div> : null}
    <nav className="evaluation-tabs" aria-label="Evaluatiewerkruimte">
      {tabs.map((item) => <button key={item} className={tab === item ? "active" : ""} onClick={() => setTab(item)}>{tabLabels[item]}</button>)}
    </nav>
    {tab === "suites" || tab === "datasets" ? <SuiteList suites={suites} datasetMode={tab === "datasets"} /> : null}
    {tab === "runs" ? <RunList runs={runs} onCases={(id) => { setSelectedRun(id); setTab("cases"); }} /> : null}
    {tab === "comparisons" ? <ComparisonSummary runs={runs} comparison={comparisons[0]} /> : null}
    {tab === "model comparisons" ? <ModelComparisonMatrix runs={runs} comparison={modelComparisons[0]} /> : null}
    {tab === "candidate pools" ? <CandidatePoolList pools={candidatePools} /> : null}
    {tab === "pipelines" ? <PipelineList pipelines={pipelines} /> : null}
    {tab === "reranking" ? <RerankingRunList runs={rerankingRuns} /> : null}
    {tab === "discovery" ? <DiscoveryList assessments={discovery} /> : null}
    {tab === "cases" ? <CaseList runs={runs} selectedRun={selectedRun} onSelect={setSelectedRun} cases={cases} /> : null}
    {tab === "migrations" ? <MigrationList migrations={migrations} /> : null}
  </div>;
}

function CandidatePoolList({ pools }: { pools: RetrievalCandidatePool[] }) {
  if (!pools.length) return <Empty label="Er zijn geen onveranderlijke retrieval-kandidaatpools geregistreerd." />;
  return <section className="evaluation-grid">{pools.map((pool) => <article className="panel" key={pool.id}>
    <div className="evaluation-title"><strong>Bevroren top-{pool.candidate_count}</strong><span className="status-chip completed">onveranderlijk</span></div>
    <p>{pool.source_index_ref}</p><dl className="evaluation-facts"><div><dt>Embeddingruimte</dt><dd>{short(pool.source_embedding_space)}</dd></div><div><dt>Retrievalconfiguratie</dt><dd>{short(pool.retrieval_config_digest)}</dd></div></dl>
    <code>{pool.fingerprint}</code>
  </article>)}</section>;
}

function PipelineList({ pipelines }: { pipelines: RetrievalPipelineIdentity[] }) {
  if (!pipelines.length) return <Empty label="Er zijn geen onveranderlijke retrievalpipeline-identiteiten geregistreerd." />;
  return <section className="evaluation-grid">{pipelines.map((pipeline) => <article className="panel" key={pipeline.id}>
    <div className="evaluation-title"><strong>{pipeline.reranker_deployment_id ? "Pipeline met reranking" : "Controlepipeline"}</strong><span className="status-chip completed">{pipeline.migration_class}</span></div>
    <p>Kandidaat-k {pipeline.candidate_k} → uitvoer-k {pipeline.output_k}</p><dl className="evaluation-facts"><div><dt>Embeddingruimte</dt><dd>{short(pipeline.embedding_space_ref)}</dd></div><div><dt>Reranker</dt><dd>{pipeline.reranker_deployment_id ? short(pipeline.reranker_deployment_id) : "geen"}</dd></div></dl>
    <code>{pipeline.identity_digest}</code>
  </article>)}</section>;
}

function RerankingRunList({ runs }: { runs: RerankingRun[] }) {
  if (!runs.length) return <Empty label="Er zijn geen voltooide reranking-runs met vaste pool geregistreerd." />;
  return <section className="evaluation-grid">{runs.map((run) => <article className="panel run-card" key={run.id}>
    <div className="evaluation-title"><span className={`status-chip ${run.status}`}>{statusText(run.status)}</span><strong>Reranking met vaste pool</strong></div>
    <MetricStrip metrics={run.aggregate_metrics} /><p>{run.completed_cases} / {run.expected_cases} cases · {run.error_count} fouten</p>
    <p>Rerank-p95 {formatMs(run.latency_metrics.rerank_p95_ms)} · totaal-p95 {formatMs(run.latency_metrics.total_p95_ms)}</p>
    <code>{run.candidate_pool_set_fingerprint}</code>
  </article>)}</section>;
}

function DiscoveryList({ assessments }: { assessments: DiscoveryAssessment[] }) {
  if (!assessments.length) return <Empty label="Er zijn geen begrensde ontdekkingsbeoordelingen geregistreerd." />;
  return <section className="evaluation-grid">{assessments.map((item) => <article className="panel" key={item.id}>
    <div className="evaluation-title"><strong>{item.candidate_key}</strong><span className={`status-chip ${item.status}`}>{statusText(item.status)}</span></div>
    <p>{item.repository_id}@{item.resolved_commit_sha.slice(0, 12)}</p><p>{item.rationale}</p>
    <dl className="evaluation-facts"><div><dt>Artifact</dt><dd>{formatOptionalBytes(item.artifact_evidence.bytes)}</dd></div><div><dt>Beveiliging</dt><dd>{stringValue(item.security_state.status)}</dd></div><div><dt>GPU-geschiktheid</dt><dd>{stringValue(item.gpu_fit.fits)}</dd></div><div><dt>Licentie</dt><dd>{stringValue(item.license_state.status)}</dd></div></dl>
    <code>{item.evidence_fingerprint}</code>
  </article>)}</section>;
}

function ModelComparisonMatrix({ runs, comparison }: { runs: EvaluationRun[]; comparison?: ModelComparison }) {
  if (!comparison) return <Empty label="Er is nog geen volwaardige kandidaatvergelijking geregistreerd." />;
  const baseline = runs.find((run) => run.id === comparison.current_run_id);
  if (!baseline) return <Empty label="De basislijnrun van de vergelijking is niet beschikbaar." />;
  const baselineLatency = comparison.candidates.find((item) => item.status === "evaluated")?.latency_ms ?? {};
  const rows = [{
    key: "current", label: "nomic-basislijn", status: "current", metrics: baseline.aggregate_metrics,
    critical: 0, p50: baselineLatency.baseline_p50, p95: baselineLatency.baseline_p95,
    vram: undefined,
  }, ...comparison.candidates.map((item) => ({
    key: item.candidate_key, label: item.label, status: item.status,
    metrics: item.quality_metrics ?? {}, critical: item.critical_regressions,
    p50: item.latency_ms.p50, p95: item.latency_ms.p95,
    vram: numericValue(item.resource_evidence.resident_vram_bytes),
  }))];
  return <article className="panel comparison-card"><div className="evaluation-title"><GitCompare size={20} /><div><h3>{comparison.title}</h3><p>Ruw projectbewijs; onbekend blijft onbekend. Geen gewogen score of automatische cutover.</p></div></div>
    <div className="model-comparison-table" role="table" aria-label="Vergelijking van embeddingkandidaten">
      <div role="row"><strong>Kandidaat</strong><strong>R@5</strong><strong>R@10</strong><strong>MRR</strong><strong>nDCG@10</strong><strong>Kritiek</strong><strong>p50</strong><strong>p95</strong><strong>VRAM in gebruik</strong><strong>Status</strong></div>
      {rows.map((row) => <div role="row" key={row.key}><strong>{row.label}</strong>
        <span>{formatMetric(row.metrics.recall_at_5)}</span><span>{formatMetric(row.metrics.recall_at_10)}</span>
        <span>{formatMetric(row.metrics.mrr)}</span><span>{formatMetric(row.metrics.ndcg_at_10)}</span>
        <span>{row.critical ?? "—"}</span><span>{formatMs(row.p50)}</span><span>{formatMs(row.p95)}</span>
        <span>{row.vram == null ? "—" : formatBytes(row.vram)}</span><span className={`status-chip ${row.status}`}>{statusText(row.status)}</span>
      </div>)}
    </div><p><AlertTriangle size={15} /> Vergelijkbaarheid: {statusText(comparison.comparability)}. Blokkades van kandidaten blijven zichtbaar in het adviesbewijs.</p>
  </article>;
}

function SuiteList({ suites, datasetMode }: { suites: EvaluationSuite[]; datasetMode: boolean }) {
  if (!suites.length) return <Empty label="Er zijn geen onveranderlijke evaluatiesuiterevisies geregistreerd." />;
  return <section className="evaluation-grid">{suites.map((suite) => <article className="panel" key={suite.id}>
    <span className="eyebrow">{datasetMode ? "Datasetrevisie" : "Suiterevisie"}</span>
    <h3>{suite.name}</h3><p>{suite.description}</p><dl className="evaluation-facts">
      <div><dt>Revisie</dt><dd>{suite.latest_revision}</dd></div>
      <div><dt>Cases</dt><dd>{suite.case_count}</dd></div>
      <div><dt>Kritiek</dt><dd>{suite.critical_case_count}</dd></div>
    </dl><code>{suite.latest_revision_id}</code>
  </article>)}</section>;
}

function RunList({ runs, onCases }: { runs: EvaluationRun[]; onCases: (id: string) => void }) {
  if (!runs.length) return <Empty label="Er is geen baseline- of shadow-evaluatierun geregistreerd." />;
  return <section className="evaluation-grid">{runs.map((run) => <article className="panel run-card" key={run.id}>
    <div className="evaluation-title"><span className={`status-chip ${run.status}`}>{statusText(run.status)}</span><strong>{targetKindLabel(run.target_kind).toUpperCase()}</strong></div>
    <code>{run.target_index_ref}</code><MetricStrip metrics={run.aggregate_metrics} />
    <p>{run.completed_cases} / {run.expected_cases} cases · {run.error_count} fouten</p>
    <button onClick={() => onCases(run.id)}>Case-bewijs bekijken</button>
  </article>)}</section>;
}

function ComparisonSummary({ runs, comparison }: { runs: EvaluationRun[]; comparison?: EvaluationComparison }) {
  const current = runs.find((run) => run.target_kind === "current" && run.status.startsWith("completed"));
  const shadow = runs.find((run) => run.target_kind === "shadow" && run.status.startsWith("completed"));
  if (!current || !shadow || !comparison) return <Empty label="Een bewaarde, vergelijkbare vergelijking tussen HUIDIG en SHADOW is vereist." />;
  const metrics = Object.keys(current.aggregate_metrics);
  return <article className="panel comparison-card"><div className="evaluation-title"><GitCompare size={20} /><h3>Huidig versus shadow</h3></div>
    <div className="comparison-table"><div><strong>Meting</strong><strong>Huidig</strong><strong>Shadow</strong><strong>Delta</strong></div>
    {metrics.map((metric) => { const delta = shadow.aggregate_metrics[metric] - current.aggregate_metrics[metric]; return <div key={metric}>
      <span>{metric.replaceAll("_", " ")}</span><span>{formatMetric(current.aggregate_metrics[metric])}</span>
      <span>{formatMetric(shadow.aggregate_metrics[metric])}</span><span>{delta >= 0 ? "+" : ""}{formatMetric(delta)}</span>
    </div>; })}</div><div className="comparison-verdict"><span className={`status-chip ${comparison.promotion_eligibility}`}>{statusText(comparison.promotion_eligibility)}</span><span>{comparison.improved_cases} verbeterd · {comparison.regressed_cases} achteruitgegaan · {comparison.unchanged_cases} ongewijzigd · {comparison.critical_regressions} kritieke achteruitgangen</span></div>
    <p><AlertTriangle size={15} /> Promotie uitgevoerd: nee. Vergelijkbaarheid: {statusText(comparison.comparability)}.</p>
  </article>;
}

function CaseList({ runs, selectedRun, onSelect, cases }: { runs: EvaluationRun[]; selectedRun: string | null; onSelect: (id: string) => void; cases: EvaluationCaseResult[] }) {
  return <div className="case-workspace"><label>Evaluatierun<select value={selectedRun ?? ""} onChange={(event) => onSelect(event.target.value)}>
    {runs.map((run) => <option key={run.id} value={run.id}>{targetKindLabel(run.target_kind)} · {run.id.slice(0, 8)}</option>)}</select></label>
    {!cases.length ? <Empty label="Er is geen begrensd bewijs per case beschikbaar voor deze run." /> : <section className="case-list">{cases.map((item) => <article className="panel" key={item.id}>
      <div className="evaluation-title"><strong>{item.case_key}</strong>{item.critical ? <span className="critical-chip">kritiek</span> : null}</div>
      <p>Eerste relevante rang: {item.first_relevant_rank ?? "geen treffer"} · {formatDecimal(item.latency_ms, 1)} ms</p>
      <MetricStrip metrics={item.metrics} /><details><summary>{item.ranked_results.length} gerangschikte ID's</summary>
      <ol>{item.ranked_results.map((result) => <li key={result.chunk_id}><code>{result.chunk_id}</code><span>{formatDecimal(result.score, 6)}</span></li>)}</ol></details>
    </article>)}</section>}
  </div>;
}

function MigrationList({ migrations }: { migrations: EmbeddingMigration[] }) {
  if (!migrations.length) return <Empty label="Er is geen geïsoleerde embeddingmigratie geregistreerd." />;
  return <section className="evaluation-grid">{migrations.map((item) => { const percent = item.total_chunks ? item.completed_chunks / item.total_chunks * 100 : 0; return <article className="panel migration-card" key={item.id}>
    <div className="evaluation-title"><strong>{statusText(item.status)}</strong>{item.evaluation_eligibility ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}</div>
    <code>{item.target_index_ref}</code><div className="migration-progress" aria-label={`${formatDecimal(percent, 1)}% voltooid`}><span style={{ width: `${percent}%` }} /></div>
    <p>{item.completed_chunks} / {item.total_chunks} chunks · {item.failed_chunks} mislukt · {item.retried_chunks} opnieuw geprobeerd</p>
    <small>Prioriteit {item.priority} · batch {item.batch_size} · gelijktijdigheid {item.concurrency}</small>
  </article>; })}</section>;
}

function MetricStrip({ metrics }: { metrics: Record<string, number> }) { return <div className="metric-strip">{Object.entries(metrics).map(([key, value]) => <span key={key}><small>{key.replaceAll("_", " ")}</small><strong>{formatMetric(value)}</strong></span>)}</div>; }
function Empty({ label }: { label: string }) { return <div className="state-card"><Database size={18} />{label}</div>; }
function formatMetric(value: number | undefined): string { return value == null ? "—" : formatDecimal(value, 4); }
function formatMs(value: number | undefined): string { return value == null ? "—" : `${formatDecimal(value, 1)} ms`; }
function numericValue(value: unknown): number | undefined { return typeof value === "number" ? value : undefined; }
function formatBytes(value: number): string { return `${formatDecimal(value / 1024 ** 3, 2)} GiB`; }
function formatOptionalBytes(value: unknown): string { return typeof value === "number" ? formatBytes(value) : "—"; }
function stringValue(value: unknown): string { return value == null ? "onbekend" : String(value).replaceAll("_", " "); }
function short(value: string): string { return value.length > 18 ? `${value.slice(0, 12)}…` : value; }
