import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EvaluationWorkspace } from "./EvaluationWorkspace";

function mockEvaluation(): void {
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    let payload: unknown = [];
    if (url.endsWith("/api/v1/evaluation-suites")) payload = [{
      id: "suite-1", project_id: "project-1", key: "examplerag-retrieval",
      name: "ExampleRAG Retrieval Evaluation", description: "Reviewed production corpus cases",
      latest_revision_id: "revision-1", latest_revision: "v1", case_count: 30,
      critical_case_count: 3, created_at: "2026-08-25T12:00:00Z",
    }];
    if (url.endsWith("/api/v1/evaluation-runs")) payload = [
      { id: "shadow-run", project_id: "project-1", suite_revision_id: "revision-1",
        target_kind: "shadow", target_index_ref: "rag_dense_modelforge-rag_m6",
        embedding_space_ref: "space-shadow", status: "completed", corpus_revision: "corpus",
        retrieval_config_digest: "a".repeat(64), environment_fingerprint: {},
        environment_digest: "b".repeat(64), expected_cases: 30, completed_cases: 30,
        error_count: 0, aggregate_metrics: { recall_at_5: .9, recall_at_10: .97, mrr: .81, ndcg_at_10: .84 },
        created_at: "2026-08-25T12:00:00Z" },
      { id: "current-run", project_id: "project-1", suite_revision_id: "revision-1",
        target_kind: "current", target_index_ref: "rag_dense_nomic-embed-text_v1",
        embedding_space_ref: "legacy-observed", status: "completed", corpus_revision: "corpus",
        retrieval_config_digest: "a".repeat(64), environment_fingerprint: {},
        environment_digest: "c".repeat(64), expected_cases: 30, completed_cases: 30,
        error_count: 0, aggregate_metrics: { recall_at_5: .85, recall_at_10: .93, mrr: .78, ndcg_at_10: .8 },
        created_at: "2026-08-25T11:00:00Z" },
    ];
    if (url.endsWith("/api/v1/embedding-migrations")) payload = [{
      id: "migration-1", project_id: "project-1", source_embedding_space: "legacy-observed",
      target_embedding_space_id: "space-shadow", source_index_ref: "rag_dense_nomic-embed-text_v1",
      target_index_ref: "rag_dense_modelforge-rag_m6", corpus_revision: "corpus",
      status: "ready_for_evaluation", total_chunks: 597, completed_chunks: 597,
      failed_chunks: 0, retried_chunks: 2, batch_size: 32, concurrency: 1,
      priority: "background", preflight_evidence: {}, progress_evidence: {},
      validation_evidence: { passed: true }, operational_metrics: {},
      evaluation_eligibility: true, cancel_requested: false,
      created_at: "2026-08-25T10:00:00Z", updated_at: "2026-08-25T10:05:00Z",
    }];
    if (url.endsWith("/api/v1/evaluation-comparisons")) payload = [{
      id: "comparison-1", project_id: "project-1", baseline_run_id: "current-run",
      candidate_run_id: "shadow-run", comparability: "comparable", comparability_evidence: {},
      metric_deltas: { recall_at_10: .04 }, improved_cases: 8, unchanged_cases: 20,
      regressed_cases: 2, critical_regressions: 0, case_comparisons: [],
      promotion_eligibility: "eligible", eligibility_evidence: { promotion_performed: false },
      created_at: "2026-08-25T13:00:00Z",
    }];
    if (url.endsWith("/api/v1/model-comparisons")) payload = [{
      id: "matrix-1", project_id: "project-1", capability_contract_id: "contract-1",
      suite_revision_id: "revision-1", current_run_id: "current-run",
      title: "ExampleRAG embedding candidates", comparability: "comparable",
      evidence_fingerprint: "d".repeat(64), created_at: "2026-08-25T14:00:00Z",
      candidates: [{ candidate_key: "qwen-retrieval", label: "Qwen retrieval-aware",
        status: "evaluated", evaluation_run_id: "shadow-run", embedding_space: "space-shadow",
        artifact_size_bytes: 1200, quality_metrics: { recall_at_5: .9, recall_at_10: .97, mrr: .81, ndcg_at_10: .84 },
        metric_deltas: { recall_at_10: .04 }, critical_regressions: 1,
        case_outcomes: { improved: 8, unchanged: 20, regressed: 2 }, comparability: "comparable",
        latency_ms: { baseline_p50: 95, baseline_p95: 160, p50: 255, p95: 312 },
        resource_evidence: { resident_vram_bytes: 1500000000 }, migration_impact: {},
        security_state: {}, provenance: { evidence_level: "A" }, blockers: [] }],
    }];
    if (url.endsWith("/api/v1/retrieval-candidate-pools")) payload = [{
      id: "pool-1", project_id: "project-1", suite_revision_id: "revision-1",
      evaluation_case_id: "case-1", source_embedding_space: "space-shadow",
      source_index_ref: "rag_dense_shadow", corpus_revision: "corpus",
      retrieval_config_digest: "e".repeat(64), candidate_count: 40,
      ordered_candidates: [], fingerprint: "f".repeat(64),
      created_at: "2026-08-25T14:00:00Z", immutable_at: "2026-08-25T14:00:00Z",
    }];
    if (url.endsWith("/api/v1/retrieval-pipeline-identities")) payload = [{
      id: "pipeline-1", project_id: "project-1", embedding_space_ref: "space-shadow",
      sparse_config_digest: "a".repeat(64), fusion_config_digest: "b".repeat(64),
      reranker_deployment_id: "reranker-1", reranker_config_digest: "c".repeat(64),
      candidate_k: 40, output_k: 10, identity_digest: "d".repeat(64), configuration: {},
      migration_class: "behavioral", created_at: "2026-08-25T14:00:00Z",
      immutable_at: "2026-08-25T14:00:00Z",
    }];
    if (url.endsWith("/api/v1/reranking-runs")) payload = [{
      id: "rerank-run-1", project_id: "project-1", suite_revision_id: "revision-1",
      pipeline_identity_id: "pipeline-1", control_pipeline_identity_id: "control-1",
      reranker_deployment_id: "reranker-1", status: "completed", corpus_revision: "corpus",
      candidate_pool_set_fingerprint: "f".repeat(64), environment_fingerprint: {},
      environment_digest: "a".repeat(64), expected_cases: 33, completed_cases: 33,
      error_count: 0, aggregate_metrics: { mrr: .5, ndcg_at_10: .6 },
      latency_metrics: { rerank_p95_ms: 719, total_p95_ms: 812 },
      created_at: "2026-08-25T14:00:00Z",
    }];
    if (url.endsWith("/api/v1/discovery-assessments")) payload = [{
      id: "discovery-1", upstream_snapshot_id: "snapshot-1", candidate_key: "bge-m3",
      repository_id: "BAAI/bge-m3", resolved_commit_sha: "a".repeat(40),
      artifact_evidence: { bytes: 2317574698 }, security_state: { status: "risk_detected" },
      license_state: { status: "captured_unreviewed" }, gpu_fit: { fits: "not_assessed" },
      status: "discovery_security_blocked", rationale: "Unsafe serialization blocks execution.",
      evidence_fingerprint: "b".repeat(64), created_at: "2026-08-25T14:00:00Z",
      immutable_at: "2026-08-25T14:00:00Z",
    }];
    if (url.endsWith("/evaluation-runs/shadow-run/cases")) payload = [{
      id: "result-1", run_id: "shadow-run", case_id: "case-1", case_key: "critical-query",
      critical: true, ranked_results: [{ chunk_id: "chunk-1", score: .03 }],
      relevant_results: ["chunk-1"], first_relevant_rank: 1,
      metrics: { recall_at_5: 1, recall_at_10: 1, mrr: 1, ndcg_at_10: 1 },
      latency_ms: 12.5,
    }];
    return Promise.resolve(new Response(JSON.stringify(payload)));
  }));
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("M6 evaluation workspace", () => {
  it("shows real current and shadow runs without claiming cutover", async () => {
    mockEvaluation(); render(<EvaluationWorkspace />);
    expect(await screen.findByText("SHADOW")).toBeInTheDocument();
    expect(screen.getByText("HUIDIG")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "vergelijkingen" }));
    expect(screen.getByText("in aanmerking")).toBeInTheDocument();
    expect(screen.getByText(/Promotie uitgevoerd: nee/)).toBeInTheDocument();
  });

  it("renders migration progress, failures, retries and background QoS", async () => {
    mockEvaluation(); render(<EvaluationWorkspace />);
    await screen.findByText("SHADOW");
    fireEvent.click(screen.getByRole("button", { name: "migraties" }));
    expect(screen.getByText("597 / 597 chunks · 0 mislukt · 2 opnieuw geprobeerd")).toBeInTheDocument();
    expect(screen.getByText(/Prioriteit background/)).toBeInTheDocument();
  });

  it("supports bounded critical-case drilldown", async () => {
    mockEvaluation(); render(<EvaluationWorkspace />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Case-bewijs bekijken" }))[0]);
    expect(await screen.findByText("critical-query")).toBeInTheDocument();
    expect(screen.getByText("kritiek")).toBeInTheDocument();
    expect(screen.getByText(/Eerste relevante rang: 1/)).toBeInTheDocument();
  });

  it("renders a multi-candidate evidence matrix without a weighted score", async () => {
    mockEvaluation(); render(<EvaluationWorkspace />);
    await screen.findByText("SHADOW");
    fireEvent.click(screen.getByRole("button", { name: "modelvergelijkingen" }));
    expect(screen.getByRole("table", { name: "Vergelijking van embeddingkandidaten" })).toBeInTheDocument();
    expect(screen.getByText("Qwen retrieval-aware")).toBeInTheDocument();
    expect(screen.getByText("1,40 GiB")).toBeInTheDocument();
    expect(screen.getByText(/Geen gewogen score of automatische cutover/)).toBeInTheDocument();
  });

  it("separates frozen pools, pipeline runs and blocked discovery evidence", async () => {
    mockEvaluation(); render(<EvaluationWorkspace />);
    await screen.findByText("SHADOW");
    fireEvent.click(screen.getByRole("button", { name: "kandidaatpools" }));
    expect(screen.getByText("Bevroren top-40")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "reranking" }));
    expect(screen.getByText("Reranking met vaste pool")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "ontdekking" }));
    expect(screen.getByText("bge-m3")).toBeInTheDocument();
    expect(screen.getByText("beveiliging geblokkeerd")).toBeInTheDocument();
  });
});
