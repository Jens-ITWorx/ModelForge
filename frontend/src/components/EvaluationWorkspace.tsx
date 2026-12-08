import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Database, GitCompare, Layers3 } from "lucide-react";

import { api } from "../lib/api";
import type {
  DiscoveryAssessment, EmbeddingMigration, EvaluationCaseResult, EvaluationComparison, EvaluationRun,
  EvaluationSuite, ModelComparison, RerankingRun, RetrievalCandidatePool, RetrievalPipelineIdentity,
} from "../types";

type Tab = "suites" | "datasets" | "runs" | "comparisons" | "model comparisons" | "candidate pools" | "pipelines" | "reranking" | "discovery" | "cases" | "migrations";
const tabs: Tab[] = ["suites", "datasets", "runs", "comparisons", "model comparisons", "candidate pools", "pipelines", "reranking", "discovery", "cases", "migrations"];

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
        cause instanceof Error ? cause.message : "Evaluation evidence could not be loaded",
      ))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!selectedRun || tab !== "cases") return;
    api.evaluationCases(selectedRun).then(setCases).catch((cause: unknown) => setError(
      cause instanceof Error ? cause.message : "Case evidence could not be loaded",
    ));
  }, [selectedRun, tab]);

  if (loading) return <div className="state-card"><span className="state-spinner" />Loading evaluation evidence…</div>;
  return <div className="evaluation-stack">
    <article className="panel evaluation-boundary">
      <Layers3 size={24} /><div><span className="eyebrow">M6–M8 · PROJECT-SPECIFIC EVIDENCE</span>
      <h2>Retrieval evaluation workspace</h2><p>Embedding, fixed-pool reranking and discovery evidence stay distinct. Eligibility is evidence, never an automatic cutover.</p></div>
    </article>
    {error ? <div className="error-banner"><strong>Evidence unavailable</strong><span>{error}</span></div> : null}
    <nav className="evaluation-tabs" aria-label="Evaluation workspace">
      {tabs.map((item) => <button key={item} className={tab === item ? "active" : ""} onClick={() => setTab(item)}>{item}</button>)}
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
  if (!pools.length) return <Empty label="No immutable retrieval candidate pools are registered." />;
  return <section className="evaluation-grid">{pools.map((pool) => <article className="panel" key={pool.id}>
    <div className="evaluation-title"><strong>Frozen top-{pool.candidate_count}</strong><span className="status-chip completed">immutable</span></div>
    <p>{pool.source_index_ref}</p><dl className="evaluation-facts"><div><dt>Embedding space</dt><dd>{short(pool.source_embedding_space)}</dd></div><div><dt>Retrieval config</dt><dd>{short(pool.retrieval_config_digest)}</dd></div></dl>
    <code>{pool.fingerprint}</code>
  </article>)}</section>;
}

function PipelineList({ pipelines }: { pipelines: RetrievalPipelineIdentity[] }) {
  if (!pipelines.length) return <Empty label="No immutable retrieval pipeline identities are registered." />;
  return <section className="evaluation-grid">{pipelines.map((pipeline) => <article className="panel" key={pipeline.id}>
    <div className="evaluation-title"><strong>{pipeline.reranker_deployment_id ? "Reranked pipeline" : "Control pipeline"}</strong><span className="status-chip completed">{pipeline.migration_class}</span></div>
    <p>Candidate k {pipeline.candidate_k} → output k {pipeline.output_k}</p><dl className="evaluation-facts"><div><dt>Embedding space</dt><dd>{short(pipeline.embedding_space_ref)}</dd></div><div><dt>Reranker</dt><dd>{pipeline.reranker_deployment_id ? short(pipeline.reranker_deployment_id) : "none"}</dd></div></dl>
    <code>{pipeline.identity_digest}</code>
  </article>)}</section>;
}

function RerankingRunList({ runs }: { runs: RerankingRun[] }) {
  if (!runs.length) return <Empty label="No completed fixed-pool reranking runs are registered." />;
  return <section className="evaluation-grid">{runs.map((run) => <article className="panel run-card" key={run.id}>
    <div className="evaluation-title"><span className={`status-chip ${run.status}`}>{run.status}</span><strong>Fixed-pool reranking</strong></div>
    <MetricStrip metrics={run.aggregate_metrics} /><p>{run.completed_cases} / {run.expected_cases} cases · {run.error_count} errors</p>
    <p>Rerank p95 {formatMs(run.latency_metrics.rerank_p95_ms)} · total p95 {formatMs(run.latency_metrics.total_p95_ms)}</p>
    <code>{run.candidate_pool_set_fingerprint}</code>
  </article>)}</section>;
}

function DiscoveryList({ assessments }: { assessments: DiscoveryAssessment[] }) {
  if (!assessments.length) return <Empty label="No bounded discovery assessments are registered." />;
  return <section className="evaluation-grid">{assessments.map((item) => <article className="panel" key={item.id}>
    <div className="evaluation-title"><strong>{item.candidate_key}</strong><span className={`status-chip ${item.status}`}>{item.status.replaceAll("_", " ")}</span></div>
    <p>{item.repository_id}@{item.resolved_commit_sha.slice(0, 12)}</p><p>{item.rationale}</p>
    <dl className="evaluation-facts"><div><dt>Artifact</dt><dd>{formatOptionalBytes(item.artifact_evidence.bytes)}</dd></div><div><dt>Security</dt><dd>{stringValue(item.security_state.status)}</dd></div><div><dt>GPU fit</dt><dd>{stringValue(item.gpu_fit.fits)}</dd></div><div><dt>License</dt><dd>{stringValue(item.license_state.status)}</dd></div></dl>
    <code>{item.evidence_fingerprint}</code>
  </article>)}</section>;
}

function ModelComparisonMatrix({ runs, comparison }: { runs: EvaluationRun[]; comparison?: ModelComparison }) {
  if (!comparison) return <Empty label="No first-class candidate comparison has been recorded." />;
  const baseline = runs.find((run) => run.id === comparison.current_run_id);
  if (!baseline) return <Empty label="The comparison baseline run is unavailable." />;
  const baselineLatency = comparison.candidates.find((item) => item.status === "evaluated")?.latency_ms ?? {};
  const rows = [{
    key: "current", label: "nomic baseline", status: "current", metrics: baseline.aggregate_metrics,
    critical: 0, p50: baselineLatency.baseline_p50, p95: baselineLatency.baseline_p95,
    vram: undefined,
  }, ...comparison.candidates.map((item) => ({
    key: item.candidate_key, label: item.label, status: item.status,
    metrics: item.quality_metrics ?? {}, critical: item.critical_regressions,
    p50: item.latency_ms.p50, p95: item.latency_ms.p95,
    vram: numericValue(item.resource_evidence.resident_vram_bytes),
  }))];
  return <article className="panel comparison-card"><div className="evaluation-title"><GitCompare size={20} /><div><h3>{comparison.title}</h3><p>Raw project evidence; unknown remains unknown. No weighted score or automatic cutover.</p></div></div>
    <div className="model-comparison-table" role="table" aria-label="Embedding candidate comparison">
      <div role="row"><strong>Candidate</strong><strong>R@5</strong><strong>R@10</strong><strong>MRR</strong><strong>nDCG@10</strong><strong>Critical</strong><strong>p50</strong><strong>p95</strong><strong>Resident VRAM</strong><strong>Status</strong></div>
      {rows.map((row) => <div role="row" key={row.key}><strong>{row.label}</strong>
        <span>{formatMetric(row.metrics.recall_at_5)}</span><span>{formatMetric(row.metrics.recall_at_10)}</span>
        <span>{formatMetric(row.metrics.mrr)}</span><span>{formatMetric(row.metrics.ndcg_at_10)}</span>
        <span>{row.critical ?? "—"}</span><span>{formatMs(row.p50)}</span><span>{formatMs(row.p95)}</span>
        <span>{row.vram == null ? "—" : formatBytes(row.vram)}</span><span className={`status-chip ${row.status}`}>{row.status}</span>
      </div>)}
    </div><p><AlertTriangle size={15} /> Comparability: {comparison.comparability}. Candidate blockers stay visible in Advisor evidence.</p>
  </article>;
}

function SuiteList({ suites, datasetMode }: { suites: EvaluationSuite[]; datasetMode: boolean }) {
  if (!suites.length) return <Empty label="No immutable evaluation suite revisions are registered." />;
  return <section className="evaluation-grid">{suites.map((suite) => <article className="panel" key={suite.id}>
    <span className="eyebrow">{datasetMode ? "DATASET REVISION" : "SUITE REVISION"}</span>
    <h3>{suite.name}</h3><p>{suite.description}</p><dl className="evaluation-facts">
      <div><dt>Revision</dt><dd>{suite.latest_revision}</dd></div>
      <div><dt>Cases</dt><dd>{suite.case_count}</dd></div>
      <div><dt>Critical</dt><dd>{suite.critical_case_count}</dd></div>
    </dl><code>{suite.latest_revision_id}</code>
  </article>)}</section>;
}

function RunList({ runs, onCases }: { runs: EvaluationRun[]; onCases: (id: string) => void }) {
  if (!runs.length) return <Empty label="No baseline or shadow evaluation run has been recorded." />;
  return <section className="evaluation-grid">{runs.map((run) => <article className="panel run-card" key={run.id}>
    <div className="evaluation-title"><span className={`status-chip ${run.status}`}>{run.status}</span><strong>{run.target_kind.toUpperCase()}</strong></div>
    <code>{run.target_index_ref}</code><MetricStrip metrics={run.aggregate_metrics} />
    <p>{run.completed_cases} / {run.expected_cases} cases · {run.error_count} errors</p>
    <button onClick={() => onCases(run.id)}>Inspect case evidence</button>
  </article>)}</section>;
}

function ComparisonSummary({ runs, comparison }: { runs: EvaluationRun[]; comparison?: EvaluationComparison }) {
  const current = runs.find((run) => run.target_kind === "current" && run.status.startsWith("completed"));
  const shadow = runs.find((run) => run.target_kind === "shadow" && run.status.startsWith("completed"));
  if (!current || !shadow || !comparison) return <Empty label="A persisted comparable CURRENT and SHADOW comparison is required." />;
  const metrics = Object.keys(current.aggregate_metrics);
  return <article className="panel comparison-card"><div className="evaluation-title"><GitCompare size={20} /><h3>Current versus shadow</h3></div>
    <div className="comparison-table"><div><strong>Metric</strong><strong>Current</strong><strong>Shadow</strong><strong>Delta</strong></div>
    {metrics.map((metric) => { const delta = shadow.aggregate_metrics[metric] - current.aggregate_metrics[metric]; return <div key={metric}>
      <span>{metric.replaceAll("_", " ")}</span><span>{formatMetric(current.aggregate_metrics[metric])}</span>
      <span>{formatMetric(shadow.aggregate_metrics[metric])}</span><span>{delta >= 0 ? "+" : ""}{formatMetric(delta)}</span>
    </div>; })}</div><div className="comparison-verdict"><span className={`status-chip ${comparison.promotion_eligibility}`}>{comparison.promotion_eligibility.replaceAll("_", " ")}</span><span>{comparison.improved_cases} improved · {comparison.regressed_cases} regressed · {comparison.unchanged_cases} unchanged · {comparison.critical_regressions} critical regressions</span></div>
    <p><AlertTriangle size={15} /> Promotion performed: no. Comparability: {comparison.comparability}.</p>
  </article>;
}

function CaseList({ runs, selectedRun, onSelect, cases }: { runs: EvaluationRun[]; selectedRun: string | null; onSelect: (id: string) => void; cases: EvaluationCaseResult[] }) {
  return <div className="case-workspace"><label>Evaluation run<select value={selectedRun ?? ""} onChange={(event) => onSelect(event.target.value)}>
    {runs.map((run) => <option key={run.id} value={run.id}>{run.target_kind} · {run.id.slice(0, 8)}</option>)}</select></label>
    {!cases.length ? <Empty label="No bounded per-case evidence is available for this run." /> : <section className="case-list">{cases.map((item) => <article className="panel" key={item.id}>
      <div className="evaluation-title"><strong>{item.case_key}</strong>{item.critical ? <span className="critical-chip">critical</span> : null}</div>
      <p>First relevant rank: {item.first_relevant_rank ?? "miss"} · {item.latency_ms.toFixed(1)} ms</p>
      <MetricStrip metrics={item.metrics} /><details><summary>{item.ranked_results.length} ranked IDs</summary>
      <ol>{item.ranked_results.map((result) => <li key={result.chunk_id}><code>{result.chunk_id}</code><span>{result.score.toFixed(6)}</span></li>)}</ol></details>
    </article>)}</section>}
  </div>;
}

function MigrationList({ migrations }: { migrations: EmbeddingMigration[] }) {
  if (!migrations.length) return <Empty label="No isolated embedding migration has been registered." />;
  return <section className="evaluation-grid">{migrations.map((item) => { const percent = item.total_chunks ? item.completed_chunks / item.total_chunks * 100 : 0; return <article className="panel migration-card" key={item.id}>
    <div className="evaluation-title"><strong>{item.status.replaceAll("_", " ")}</strong>{item.evaluation_eligibility ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}</div>
    <code>{item.target_index_ref}</code><div className="migration-progress" aria-label={`${percent.toFixed(1)}% complete`}><span style={{ width: `${percent}%` }} /></div>
    <p>{item.completed_chunks} / {item.total_chunks} chunks · {item.failed_chunks} failed · {item.retried_chunks} retried</p>
    <small>Priority {item.priority} · batch {item.batch_size} · concurrency {item.concurrency}</small>
  </article>; })}</section>;
}

function MetricStrip({ metrics }: { metrics: Record<string, number> }) { return <div className="metric-strip">{Object.entries(metrics).map(([key, value]) => <span key={key}><small>{key.replaceAll("_", " ")}</small><strong>{formatMetric(value)}</strong></span>)}</div>; }
function Empty({ label }: { label: string }) { return <div className="state-card"><Database size={18} />{label}</div>; }
function formatMetric(value: number | undefined): string { return value == null ? "—" : value.toFixed(4); }
function formatMs(value: number | undefined): string { return value == null ? "—" : `${value.toFixed(1)} ms`; }
function numericValue(value: unknown): number | undefined { return typeof value === "number" ? value : undefined; }
function formatBytes(value: number): string { return `${(value / 1024 ** 3).toFixed(2)} GiB`; }
function formatOptionalBytes(value: unknown): string { return typeof value === "number" ? formatBytes(value) : "—"; }
function stringValue(value: unknown): string { return value == null ? "unknown" : String(value).replaceAll("_", " "); }
function short(value: string): string { return value.length > 18 ? `${value.slice(0, 12)}…` : value; }
