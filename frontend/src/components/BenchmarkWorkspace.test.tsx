import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, clearOperatorCredential, setOperatorCredential } from "../lib/api";
import type {
  BenchmarkMetrics, BenchmarkRunResponse, BenchmarkSuite, CapabilityDeployment,
  CapabilityExperiment, DeploymentCandidate, ExecutionApproval, HardwareState,
  RuntimeProbe, RuntimeProfile,
} from "../types";
import { BenchmarkWorkspace } from "./BenchmarkWorkspace";

const metrics: BenchmarkMetrics = {
  initial_request_latency_ms: null,
  cold_load_latency_ms: { p50: null, p95: null, samples: 0 },
  warm_latency_ms: { p50: null, p95: null, samples: 0 },
  total_latency_ms: { p50: null, p95: null, samples: 0 },
  throughput: { successful_vectors_per_inference_second: null, inference_samples: 0, measured_vectors: 0, successful_vectors_coverage: null, successful_calls_per_observed_second: null, observed_elapsed_ms: null },
  failures: { attempted: 0, failed: 0, rate: null },
  gpu_vram: { telemetry_status: "UNKNOWN", vram_status: "UNKNOWN", gpu_utilization_status: "UNKNOWN", source: null, measured_samples: 0,
    peak_used_vram_bytes: null, peak_process_used_vram_bytes: null, minimum_free_vram_bytes: null, peak_gpu_utilization_percent: null,
    target_matched_samples: 0, target_accelerator_uuid: null },
  quality: { status: "UNKNOWN", metrics: { recall_at_k: null, mrr: null, ndcg_at_k: null }, reason: "This performance suite has no project corpus or relevance labels." },
  environment_comparable: false,
};
const suite: BenchmarkSuite = { id: "suite-1", key: "modelforge.rag-embedding.operator-performance@1", revision: 1,
  capability: "rag.embedding@1", dataset_revision: "dataset-sha256-1", definition: {}, immutable_at: "2026-09-24T10:00:00Z" };
const target = { deployment_candidate_id: "candidate-1", artifact_set_id: "artifact-1", runtime_profile_id: "profile-1", compute_node_id: "node-1", execution_approval_id: "approval-1" };
const deployment = {
  id: "deployment-1", capability: "rag.embedding", contract_version: 1, deployment_candidate_id: "candidate-1",
  production_approval_id: null, execution_approval_id: "approval-1", artifact_set_id: "artifact-1", runtime_profile_id: "profile-1",
  compute_node_id: "node-1", accelerator_id: "gpu-1", embedding_space: null, resource_envelope: {}, residency: {},
  channel: "experiment", status: "candidate", production: false, health_status: "healthy", routing_weight: 100,
  fallback_policy: {}, residency_policy: "load_on_demand", keep_warm_seconds: 0, max_concurrency: 1, max_queue_depth: 1,
  config_fingerprint: "config-1", provenance: {}, rollback_policy: {}, created_at: "2026-09-24T10:00:00Z",
} as CapabilityDeployment;
const candidate = { id: target.deployment_candidate_id, artifact_set_id: target.artifact_set_id, runtime_profile_id: target.runtime_profile_id,
  compute_node_id: target.compute_node_id, compatibility_assessment_id: "assessment-1", runtime_probe_id: "probe-1",
  channel: "lab", status: "lab_ready", production: false, health_contract: {}, measured_resources: {}, created_at: "2026-09-24T10:00:00Z" } as DeploymentCandidate;
const profile = { id: target.runtime_profile_id, artifact_set_id: target.artifact_set_id, name: "Embedding profile", modality: "embedding" } as RuntimeProfile;
const approval = { id: target.execution_approval_id, artifact_set_id: target.artifact_set_id, scope: "lab_execution", status: "approved", stale: false, revoked_at: null, expires_at: null } as ExecutionApproval;
const probe = { id: candidate.runtime_probe_id, artifact_set_id: target.artifact_set_id, runtime_profile_id: target.runtime_profile_id,
  compute_node_id: target.compute_node_id, execution_approval_id: target.execution_approval_id } as RuntimeProbe;
const route = { id: "route-1", route_key: "candidate-embedding", capability: "rag.embedding", contract_version: 1,
  capability_deployment_id: deployment.id, status: "active", purpose: "Candidate benchmark route", deployment } as CapabilityExperiment;
const hardware = { overview: { status: "active", inventory_state: "active", node_count: 1, accelerator_count: 1 }, nodes: [{ id: target.compute_node_id,
  display_name: "Lab GPU node", enabled: true, liveness: "online", lab_eligible: true, benchmark_eligible: true }] } as HardwareState;

function run(
  status: BenchmarkRunResponse["status"] = "accepted",
  id = "benchmark-1",
  createdAt = "2026-09-24T10:00:00Z",
): BenchmarkRunResponse {
  return {
    id, capability: "rag.embedding@1", suite_id: suite.id, capability_deployment_id: deployment.id, status,
    contract: { deployment_id: "serving-1", model_revision_sha: "a".repeat(40), artifact_sha256: "b".repeat(64),
      suite_key: suite.key, suite_revision: 1, dataset_revision: suite.dataset_revision, environment: {}, started_at: "2026-09-24T10:00:00Z", completed_at: null },
    target_snapshot: { deployment_candidate_id: target.deployment_candidate_id, artifact_set_id: target.artifact_set_id,
      runtime_profile_id: target.runtime_profile_id, compute_node_id: target.compute_node_id, execution_approval_id: target.execution_approval_id },
    progress: { completed_invocations: 0, total_invocations: 4, active_case: status === "running" ? "case-1" : null },
    results: { execution: { next_case_index: 0, active_case: status === "running" ? "case-1" : null, active_lab_run_id: null, attempts: [] }, metrics },
    failure_code: null, cancellation_requested_at: status === "cancel_requested" ? "2026-09-24T10:01:00Z" : null,
    created_at: createdAt, completed_at: null,
  };
}

type BenchmarkHistoryPage = { runs: BenchmarkRunResponse[]; nextCursor: string | null };
type BenchmarkHistoryApi = { benchmarkRunHistoryPage: (cursor?: string) => Promise<BenchmarkHistoryPage> };
const originalHistoryApiDescriptor = Object.getOwnPropertyDescriptor(api, "benchmarkRunHistoryPage");

function mockBenchmarkHistoryPages(...pages: BenchmarkHistoryPage[]) {
  const historyApi = api as typeof api & BenchmarkHistoryApi;
  Object.defineProperty(historyApi, "benchmarkRunHistoryPage", {
    configurable: true,
    value: vi.fn(async () => pages.shift() ?? { runs: [], nextCursor: null }),
  });
  return historyApi.benchmarkRunHistoryPage as ReturnType<typeof vi.fn>;
}

function setup(runHistory: BenchmarkRunResponse[] = []) {
  vi.spyOn(api, "benchmarkSuites").mockResolvedValue([suite]);
  vi.spyOn(api, "benchmarkRuns").mockResolvedValue(runHistory);
  mockBenchmarkHistoryPages({ runs: runHistory, nextCursor: null });
  vi.spyOn(api, "deploymentCandidates").mockResolvedValue([candidate]);
  vi.spyOn(api, "runtimeProfiles").mockResolvedValue([profile]);
  vi.spyOn(api, "executionApprovals").mockResolvedValue([approval]);
  vi.spyOn(api, "runtimeProbes").mockResolvedValue([probe]);
  vi.spyOn(api, "hardware").mockResolvedValue(hardware);
  vi.spyOn(api, "capabilityDeployments").mockResolvedValue([deployment]);
  vi.spyOn(api, "capabilityExperiments").mockResolvedValue([route]);
  vi.spyOn(api, "benchmarkRun").mockImplementation(async (id) => ({ ...run("running"), id }));
}

function selectTarget() {
  fireEvent.change(screen.getByLabelText("Prestatiesuite"), { target: { value: suite.id } });
  fireEvent.change(screen.getByLabelText("LAB-klare embeddingkandidaat"), { target: { value: candidate.id } });
  fireEvent.change(screen.getByLabelText("Capability-deployment"), { target: { value: deployment.id } });
  fireEvent.change(screen.getByLabelText("Actieve experimentroute"), { target: { value: route.id } });
}

beforeEach(() => { setOperatorCredential("synthetic-operator-only"); });
afterEach(() => {
  cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); vi.unstubAllGlobals();
  if (originalHistoryApiDescriptor) Object.defineProperty(api, "benchmarkRunHistoryPage", originalHistoryApiDescriptor);
  else Reflect.deleteProperty(api, "benchmarkRunHistoryPage");
});

describe("LAB performance benchmark workspace", () => {
  it("offers only the exact active candidate experiment and route, then retries a lost start with the same idempotency key", async () => {
    setup();
    const otherDeployment = { ...deployment, id: "deployment-other", deployment_candidate_id: "candidate-other" } as CapabilityDeployment;
    const labDeployment = { ...deployment, id: "deployment-lab", channel: "lab", status: "active" } as CapabilityDeployment;
    const unapprovedDeployment = { ...deployment, id: "deployment-unapproved", execution_approval_id: null } as CapabilityDeployment;
    const mismatchedRoute = { ...route, id: "route-other", capability_deployment_id: otherDeployment.id, deployment: otherDeployment } as CapabilityExperiment;
    const labRoute = { ...route, id: "route-lab", capability_deployment_id: labDeployment.id, deployment: labDeployment } as CapabilityExperiment;
    const unapprovedRoute = { ...route, id: "route-unapproved", capability_deployment_id: unapprovedDeployment.id, deployment: unapprovedDeployment } as CapabilityExperiment;
    vi.mocked(api.capabilityDeployments).mockResolvedValue([deployment, otherDeployment, labDeployment, unapprovedDeployment]);
    vi.mocked(api.capabilityExperiments).mockResolvedValue([route, mismatchedRoute, labRoute, unapprovedRoute]);
    const start = vi.spyOn(api, "startBenchmarkRun").mockRejectedValueOnce(new Error("Connection closed before response."))
      .mockResolvedValueOnce(run("accepted"));
    render(<BenchmarkWorkspace role="operator" />);

    const routeSelect = await screen.findByLabelText("Actieve experimentroute");
    expect(screen.getByLabelText("Prestatiesuite")).toHaveValue(suite.id);
    expect(screen.getByLabelText("LAB-klare embeddingkandidaat")).toHaveValue("");
    expect(within(routeSelect).queryByRole("option", { name: /route-other/ })).not.toBeInTheDocument();
    selectTarget();
    expect(within(screen.getByLabelText("Capability-deployment")).queryByRole("option", { name: /deployment-lab/ })).not.toBeInTheDocument();
    expect(within(screen.getByLabelText("Capability-deployment")).queryByRole("option", { name: /deployment-unapproved/ })).not.toBeInTheDocument();
    expect(within(routeSelect).queryByRole("option", { name: /route-lab/ })).not.toBeInTheDocument();
    const startButton = screen.getByRole("button", { name: "Benchmark starten" });
    expect(startButton).toBeEnabled();
    fireEvent.click(startButton);
    expect(await screen.findByRole("alert")).toHaveTextContent("Connection closed before response.");
    fireEvent.click(screen.getByRole("button", { name: "Zelfde startverzoek opnieuw proberen" }));
    await screen.findByText(/Benchmark benchmark-1 aanvaard/);

    expect(start).toHaveBeenCalledTimes(2);
    expect(start.mock.calls[0][0]).toEqual({ capability: "rag.embedding@1", suite_id: suite.id, target,
      deployment_id: deployment.id, experiment_route_id: route.id });
    expect(start.mock.calls[1][0]).toEqual(start.mock.calls[0][0]);
    expect(start.mock.calls[1][1]).toBe(start.mock.calls[0][1]);
    expect(screen.getByText(/Productieverkeer blijft op zijn huidige route/)).toBeInTheDocument();
  });

  it("shows Onbekend for absent target-matched telemetry and keeps project quality explicitly unavailable", async () => {
    const completed = run("completed");
    completed.progress.completed_invocations = 4;
    completed.completed_at = "2026-09-24T10:04:00Z";
    completed.contract.completed_at = completed.completed_at;
    setup([completed]);
    vi.spyOn(api, "benchmarkRun").mockResolvedValue(completed);
    render(<BenchmarkWorkspace role="operator" />);

    await screen.findByText("Projectkwaliteit wordt door deze suite niet gemeten.");
    const telemetry = screen.getByLabelText("GPU- en VRAM-telemetrie van het gekozen doel");
    expect(within(telemetry).getByText("GPU-telemetrie").closest("article")).toHaveTextContent("Onbekend");
    expect(within(telemetry).getByText("Piek gebruikt VRAM").closest("article")).toHaveTextContent("Onbekend");
    expect(within(telemetry).getByText("Piek GPU-gebruik").closest("article")).toHaveTextContent("Onbekend");
    expect(screen.getByText(/Recall@k, MRR en NDCG@k blijven onbekend/)).toBeInTheDocument();
    expect(screen.getByText(/wijzigt de productieroutering niet/)).toBeInTheDocument();
  });

  it("loads older benchmark runs with the opaque continuation cursor", async () => {
    const newest = run("completed", "benchmark-newest", "2026-09-24T10:00:00Z");
    const older = run("completed", "benchmark-older", "2026-09-24T09:00:00Z");
    setup([newest]);
    const historyPage = mockBenchmarkHistoryPages(
      { runs: [newest], nextCursor: "opaque-history-cursor" },
      { runs: [older], nextCursor: null },
    );
    render(<BenchmarkWorkspace role="operator" />);

    fireEvent.click(await screen.findByRole("button", { name: "Meer runs laden" }));

    expect(await screen.findByText(/benchmark-older/)).toBeInTheDocument();
    expect(historyPage).toHaveBeenNthCalledWith(2, "opaque-history-cursor");
    expect(screen.queryByRole("button", { name: "Meer runs laden" })).not.toBeInTheDocument();
  });

  it("restarts the continuation after both refresh paths move the newest page boundary", async () => {
    const initial = run("completed", "benchmark-initial", "2026-09-24T10:00:00Z");
    const previouslyLoaded = run("completed", "benchmark-previously-loaded", "2026-09-24T09:00:00Z");
    const pollRows = Array.from({ length: 50 }, (_, index) => run(
      "completed",
      `benchmark-poll-${String(index).padStart(2, "0")}`,
      new Date(Date.parse("2026-09-25T10:00:00Z") - index * 60_000).toISOString(),
    ));
    const loadRows = Array.from({ length: 50 }, (_, index) => run(
      "completed",
      `benchmark-load-${String(index).padStart(2, "0")}`,
      new Date(Date.parse("2026-09-26T10:00:00Z") - index * 60_000).toISOString(),
    ));
    const pollGapRun = run("completed", "benchmark-poll-gap", "2026-09-24T08:00:00Z");
    const loadGapRun = run("completed", "benchmark-load-gap", "2026-09-24T07:00:00Z");
    setup([initial]);
    vi.spyOn(api, "benchmarkRun").mockResolvedValue(initial);
    const historyPage = mockBenchmarkHistoryPages(
      { runs: [initial], nextCursor: "cursor-initial-page" },
      { runs: [previouslyLoaded], nextCursor: "cursor-old-tail" },
      { runs: pollRows, nextCursor: "cursor-after-poll-page" },
      { runs: [pollGapRun], nextCursor: "cursor-after-poll-gap" },
      { runs: loadRows, nextCursor: "cursor-after-full-load-page" },
      { runs: [loadGapRun], nextCursor: null },
    );
    render(<BenchmarkWorkspace role="operator" />);

    fireEvent.click(await screen.findByRole("button", { name: "Meer runs laden" }));
    expect(await screen.findByText(/benchmark-previously-loaded/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Benchmarkruns vernieuwen" }));
    expect(await screen.findByText(/benchmark-poll-00/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Meer runs laden" }));
    expect(await screen.findByText(/benchmark-poll-gap/)).toBeInTheDocument();
    expect(historyPage).toHaveBeenNthCalledWith(4, "cursor-after-poll-page");

    historyPage.mockRejectedValueOnce(new Error("temporary history outage"));
    fireEvent.click(screen.getByRole("button", { name: "Benchmarkruns vernieuwen" }));
    await screen.findByText("Benchmarkgegevens konden niet vernieuwd worden");
    fireEvent.click(screen.getByRole("button", { name: "Gegevens opnieuw laden" }));
    expect(await screen.findByText(/benchmark-load-00/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Meer runs laden" }));
    expect(await screen.findByText(/benchmark-load-gap/)).toBeInTheDocument();
    expect(historyPage).toHaveBeenNthCalledWith(7, "cursor-after-full-load-page");
  });

  it("cancels an active run and displays the cancellation-requested state", async () => {
    const running = run("running");
    setup([running]);
    const cancel = vi.spyOn(api, "cancelBenchmarkRun").mockResolvedValue(run("cancel_requested"));
    render(<BenchmarkWorkspace role="operator" />);

    fireEvent.click(await screen.findByRole("button", { name: "Run annuleren" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith(running.id));
    expect(await screen.findAllByText("annulering aangevraagd")).toHaveLength(2);
    expect(screen.getByText(/Annulering is aangevraagd/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run annuleren" })).not.toBeInTheDocument();
  });

  it("does not call operator-only LAB endpoints for a viewer", async () => {
    setup();
    clearOperatorCredential();
    render(<BenchmarkWorkspace role="viewer" />);

    expect(await screen.findByRole("status")).toHaveTextContent("operator- of beheerderssessie is vereist");
    await waitFor(() => expect(api.benchmarkSuites).not.toHaveBeenCalled());
    expect(api.benchmarkRuns).not.toHaveBeenCalled();
  });
});
