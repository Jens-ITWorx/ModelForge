import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, clearOperatorCredential, setOperatorCredential } from "../lib/api";
import type {
  CapabilityDeployment, CapabilityExperiment, DeploymentCandidate, ExecutionApproval,
  HardwareState, LabExecutionRunResponse, LabExecutionStartRequest, LabPreflightResponse,
  RuntimeProbe, RuntimeProfile,
} from "../types";
import { LabExecutionWorkspace } from "./LabExecutionWorkspace";
import { LabWorkspace } from "./LabWorkspace";

const target = {
  deployment_candidate_id: "candidate-1", artifact_set_id: "artifact-1",
  runtime_profile_id: "profile-1", compute_node_id: "node-1", execution_approval_id: "approval-1",
};
const candidate: DeploymentCandidate = {
  id: target.deployment_candidate_id, artifact_set_id: target.artifact_set_id,
  runtime_profile_id: target.runtime_profile_id, compute_node_id: target.compute_node_id,
  compatibility_assessment_id: "assessment-1", runtime_probe_id: "probe-1",
  channel: "lab", status: "lab_ready", production: false, health_contract: {}, measured_resources: {},
  created_at: "2026-09-25T08:00:00Z",
};
const profile = { id: target.runtime_profile_id, artifact_set_id: target.artifact_set_id, name: "Embedding profile", modality: "embedding", fingerprint: "profile-fingerprint" } as RuntimeProfile;
const approval: ExecutionApproval = {
  id: target.execution_approval_id, artifact_set_id: target.artifact_set_id,
  scope: "lab_execution", status: "approved", evidence_fingerprint: "approval-fingerprint",
  reason: "private review note", approved_by: "operator", approved_at: "2026-09-25T08:00:00Z",
  expires_at: null, revoked_at: null, stale: false,
};
const probe: RuntimeProbe = {
  id: candidate.runtime_probe_id, artifact_set_id: target.artifact_set_id,
  runtime_profile_id: target.runtime_profile_id, compute_node_id: target.compute_node_id,
  compatibility_assessment_id: candidate.compatibility_assessment_id,
  execution_approval_id: approval.id, status: "completed", phase: "completed", attempt_count: 1,
  cancel_requested: false, load_result: {}, health_result: {}, inference_result: {}, unload_result: {},
  measured_resources: {}, runtime_facts: {}, environment_fingerprint: "probe-fingerprint",
  failure_code: null, started_at: "2026-09-25T08:00:00Z", finished_at: "2026-09-25T08:00:01Z",
  created_at: "2026-09-25T08:00:00Z", updated_at: "2026-09-25T08:00:01Z",
};
const deployment: CapabilityDeployment = {
  id: "deployment-1", capability: "rag.embedding", contract_version: 1,
  deployment_candidate_id: candidate.id, production_approval_id: null, execution_approval_id: approval.id,
  artifact_set_id: candidate.artifact_set_id, runtime_profile_id: candidate.runtime_profile_id,
  compute_node_id: candidate.compute_node_id, accelerator_id: "gpu-1", embedding_space: null,
  resource_envelope: {} as CapabilityDeployment["resource_envelope"],
  residency: {} as CapabilityDeployment["residency"], channel: "experiment", status: "candidate",
  production: false, health_status: "healthy", routing_weight: 0, fallback_policy: {},
  residency_policy: "load_on_demand", keep_warm_seconds: 0, max_concurrency: 1, max_queue_depth: 1,
  config_fingerprint: "deployment-fingerprint", provenance: {}, rollback_policy: {}, created_at: "2026-09-25T08:00:00Z",
};
const route: CapabilityExperiment = {
  id: "route-1", route_key: "candidate-embedding", capability: "rag.embedding", contract_version: 1,
  capability_deployment_id: deployment.id, status: "active", purpose: "Selected candidate test", deployment,
};
const hardware: HardwareState = {
  overview: { status: "active", inventory_state: "active", node_count: 1, accelerator_count: 1 },
  nodes: [{
    id: target.compute_node_id, identity_key: "node-key", identity_source: "registered", hostname: "lab-node",
    display_name: "Lab GPU node", status: "active", os_version: { value: "Linux", availability: "known" },
    kernel_version: { value: "6.1", availability: "known" }, cpu_model: { value: "CPU", availability: "known" },
    logical_cpu_count: { value: 8, availability: "known" }, physical_core_count: { value: 4, availability: "known" },
    total_ram_bytes: { value: 1, availability: "known" }, available_ram_bytes: { value: 1, availability: "known" },
    first_seen_at: "2026-09-25T08:00:00Z", enabled: true, liveness: "online", agent_health: "healthy",
    observation_source: "remote_agent", supported_capabilities: [], labels: {}, production_eligible: false,
    lab_eligible: true, benchmark_eligible: false, generation: 1, storage: [], accelerators: [],
  }],
};
const initialVisibilityDescriptor = Object.getOwnPropertyDescriptor(document, "visibilityState");

function preflight(body: LabExecutionStartRequest, blockers: string[] = [], passed = true): LabPreflightResponse {
  return {
    input_summary: { sha256: "a".repeat(64), item_count: 1, encoded_bytes: JSON.stringify(body.input.payload).length },
    binding: passed ? {
      ...body.target, capability: "rag.embedding", contract_version: 1,
      compatibility_assessment_id: candidate.compatibility_assessment_id, runtime_probe_id: candidate.runtime_probe_id,
      runtime_profile_fingerprint: profile.fingerprint, assessment_fingerprint: "c".repeat(64),
      approval_evidence_fingerprint: approval.evidence_fingerprint, probe_environment_fingerprint: probe.environment_fingerprint,
      accelerator_id: deployment.accelerator_id,
    } : null,
    limits: body.limits, blockers, checks_passed: passed,
    execution_started: false, permission_granted: false,
  };
}

function run(status: LabExecutionRunResponse["status"] = "accepted"): LabExecutionRunResponse {
  return {
    id: "lab-run-1", capability: "rag.embedding@1", status,
    target_snapshot: {
      deployment_id: deployment.id, candidate_id: candidate.id, experiment_route_id: route.id,
      artifact_set_id: candidate.artifact_set_id, runtime_profile_id: candidate.runtime_profile_id,
      compute_node_id: candidate.compute_node_id, execution_approval_id: approval.id,
    },
    input_summary: { sha256: "f".repeat(64), item_count: 1, encoded_bytes: 40 },
    output_metadata: null, worker_observations: null, failure_code: null,
    input_payload_expires_at: "2026-09-25T08:05:00Z", retention_seconds: 300,
    created_at: "2026-09-25T08:00:00Z", started_at: status === "running" ? "2026-09-25T08:00:01Z" : null,
    cancellation_requested_at: status === "cancel_requested" ? "2026-09-25T08:00:02Z" : null,
    cancellation_acknowledged_at: status === "cancelled" ? "2026-09-25T08:00:03Z" : null,
    finished_at: ["completed", "failed", "cancelled", "interrupted"].includes(status) ? "2026-09-25T08:00:04Z" : null,
  };
}

function setup() {
  vi.spyOn(api, "deploymentCandidates").mockResolvedValue([candidate]);
  vi.spyOn(api, "runtimeProfiles").mockResolvedValue([profile]);
  vi.spyOn(api, "executionApprovals").mockResolvedValue([approval]);
  vi.spyOn(api, "runtimeProbes").mockResolvedValue([probe]);
  vi.spyOn(api, "hardware").mockResolvedValue(hardware);
  vi.spyOn(api, "capabilityDeployments").mockResolvedValue([deployment]);
  vi.spyOn(api, "capabilityExperiments").mockResolvedValue([route]);
  const check = vi.spyOn(api, "labPreflight").mockImplementation(async (body) => preflight({
    ...body, deployment_id: deployment.id, experiment_route_id: route.id,
  }));
  return { check };
}

async function selectTarget() {
  await screen.findByLabelText("Embedding-kandidaat");
  fireEvent.change(screen.getByLabelText("Embedding-kandidaat"), { target: { value: candidate.id } });
  fireEvent.change(screen.getByLabelText("Experimentdeployment"), { target: { value: deployment.id } });
  fireEvent.change(screen.getByLabelText("Actieve experimentroute"), { target: { value: route.id } });
}
async function enterAndCheck(text = "small private sample") {
  fireEvent.change(screen.getByLabelText("Embeddingtekst"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Gereedheid van verzoek controleren" }));
  await screen.findByRole("heading", { name: "Momentopnamecontroles geslaagd" });
}

beforeEach(() => {
  setOperatorCredential("synthetic-operator-only");
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(() => {
  if (initialVisibilityDescriptor) Object.defineProperty(document, "visibilityState", initialVisibilityDescriptor);
  cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers();
});

describe("LAB operator execution workspace", () => {
  it("requires explicit preflight and starts only the exact active experiment with redacted status", async () => {
    const { check } = setup();
    const invalidDeployment = { ...deployment, id: "deployment-lab-channel", channel: "lab" } as CapabilityDeployment;
    const unrelatedRoute = { ...route, id: "route-unrelated", capability_deployment_id: invalidDeployment.id, deployment: invalidDeployment } as CapabilityExperiment;
    vi.mocked(api.capabilityDeployments).mockResolvedValue([deployment, invalidDeployment]);
    vi.mocked(api.capabilityExperiments).mockResolvedValue([route, unrelatedRoute]);
    const start = vi.spyOn(api, "startLabRun").mockResolvedValue(run("accepted"));
    render(<LabExecutionWorkspace role="operator" />);
    await selectTarget();

    expect(within(screen.getByLabelText("Experimentdeployment")).queryByRole("option", { name: /deployment-lab-channel/ })).not.toBeInTheDocument();
    expect(within(screen.getByLabelText("Actieve experimentroute")).queryByRole("option", { name: /route-unrelated/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Embeddingrun starten" })).toBeDisabled();
    await enterAndCheck("small private sample");
    expect(start).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Embeddingrun starten" }));
    await screen.findByRole("heading", { name: "Runstatus en resultaat" });

    const expectedBody: LabExecutionStartRequest = {
      target, input: { capability: "rag.embedding", payload: { input: "small private sample", input_type: "raw" } },
      contract_version: 1,
      limits: { timeout_seconds: 60, queue_timeout_seconds: 10, retention_seconds: 300, max_output_bytes: 65536, concurrency: 1 },
      deployment_id: deployment.id, experiment_route_id: route.id,
    };
    expect(check).toHaveBeenCalledWith({ target, input: expectedBody.input, contract_version: 1, limits: expectedBody.limits });
    expect(start).toHaveBeenCalledOnce();
    expect(start.mock.calls[0][0]).toEqual(expectedBody);
    expect(start.mock.calls[0][1]).toMatch(/^[0-9a-f-]{36}$/);
    expect(screen.getByLabelText("Embeddingtekst")).toHaveValue("");
    expect(screen.queryByText("small private sample")).not.toBeInTheDocument();
    expect(screen.getByText("Van aanvaarding tot einde").closest("article")).toHaveTextContent("Onbekend");
    expect(screen.getByText("Wachttijd in gateway").closest("article")).toHaveTextContent("Onbekend");
    expect(screen.getByText("Gebruikt VRAM").closest("article")).toHaveTextContent("Onbekend");
    expect(screen.getByText("GPU-gebruik").closest("article")).toHaveTextContent("Onbekend");
    expect(screen.getByText(/Productieroutes en -verkeer blijven ongewijzigd/)).toBeInTheDocument();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("renders typed readable blockers and never enables start for a blocked preflight", async () => {
    const { check } = setup();
    check.mockImplementation(async (body) => preflight({ ...body, deployment_id: deployment.id, experiment_route_id: route.id }, ["NODE_NOT_READY", "SYNTHETIC_BLOCKER"], false));
    const start = vi.spyOn(api, "startLabRun");
    render(<LabExecutionWorkspace role="operator" />);
    await selectTarget();
    fireEvent.change(screen.getByLabelText("Embeddingtekst"), { target: { value: "sample" } });
    fireEvent.click(screen.getByRole("button", { name: "Gereedheid van verzoek controleren" }));

    await screen.findByRole("heading", { name: "Verzoek geblokkeerd" });
    expect(screen.getByText(/rekennode is niet meer online, ingeschakeld en geschikt voor LAB/i)).toBeInTheDocument();
    expect(screen.getByText("NODE_NOT_READY", { selector: "code" })).toBeInTheDocument();
    expect(screen.getByText("SYNTHETIC_BLOCKER", { selector: "code" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Embeddingrun starten" })).toBeDisabled();
    expect(start).not.toHaveBeenCalled();
  });

  it("retries an uncertain start with the same request and key, then drops the input from the form", async () => {
    setup();
    const start = vi.spyOn(api, "startLabRun").mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(run("accepted"));
    render(<LabExecutionWorkspace role="operator" />);
    await selectTarget();
    await enterAndCheck("one-time sample");
    fireEvent.click(screen.getByRole("button", { name: "Embeddingrun starten" }));

    await screen.findByText(/opnieuw proberen verstuurt hetzelfde verzoek met dezelfde idempotentiesleutel/i);
    expect(screen.getByLabelText("Embeddingtekst")).toHaveValue("one-time sample");
    const retry = screen.getByRole("button", { name: "Zelfde startverzoek opnieuw proberen" });
    expect(retry).toBeEnabled();
    fireEvent.click(retry);
    await screen.findByRole("heading", { name: "Runstatus en resultaat" });

    expect(start).toHaveBeenCalledTimes(2);
    expect(start.mock.calls[1][0]).toEqual(start.mock.calls[0][0]);
    expect(start.mock.calls[1][1]).toBe(start.mock.calls[0][1]);
    expect(screen.getByLabelText("Embeddingtekst")).toHaveValue("");
    expect(screen.queryByText("one-time sample")).not.toBeInTheDocument();
  });

  it("polls status, requests cancellation, and waits for worker acknowledgement", async () => {
    setup();
    const accepted = run("accepted");
    const running = run("running");
    const cancellationRequested = run("cancel_requested");
    const cancelled = run("cancelled");
    const read = vi.spyOn(api, "labRun").mockResolvedValueOnce(running).mockResolvedValueOnce(cancelled);
    vi.spyOn(api, "startLabRun").mockResolvedValue(accepted);
    const cancel = vi.spyOn(api, "cancelLabRun").mockResolvedValue(cancellationRequested);
    let poll: (() => void) | null = null;
    const scheduleInterval = window.setInterval.bind(window);
    vi.spyOn(window, "setInterval").mockImplementation((callback, delay, ...args) => {
      if (delay !== 2500) return scheduleInterval(callback, delay, ...args);
      poll = callback as () => void;
      return -1;
    });
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    render(<LabExecutionWorkspace role="operator" />);
    await selectTarget();
    await enterAndCheck();
    fireEvent.click(screen.getByRole("button", { name: "Embeddingrun starten" }));
    await screen.findByRole("heading", { name: "Runstatus en resultaat" });

    expect(poll).toBeTypeOf("function");
    await act(async () => { poll?.(); await Promise.resolve(); });
    expect(read).toHaveBeenCalledWith(accepted.id);
    expect(await screen.findByText(/worker voert het begrensde tekst-embeddingverzoek uit/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run annuleren" }));
    await screen.findByText(/Annulering is aangevraagd/);
    expect(cancel).toHaveBeenCalledWith(accepted.id);
    expect(screen.queryByRole("button", { name: "Run annuleren" })).not.toBeInTheDocument();

    await act(async () => { poll?.(); await Promise.resolve(); });
    expect(await screen.findByText(/De worker heeft de annulering bevestigd/)).toBeInTheDocument();
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByText(/Annulering bevestigd om/)).toBeInTheDocument();
  });

  it("keeps the last confirmed run visible when a typed status read fails", async () => {
    setup();
    const accepted = run("accepted");
    vi.spyOn(api, "startLabRun").mockResolvedValue(accepted);
    vi.spyOn(api, "labRun").mockRejectedValue(new ApiError("synthetic response detail", 503, {}, "DATABASE_OFFLINE", "corr-17"));
    render(<LabExecutionWorkspace role="operator" />);
    await selectTarget();
    await enterAndCheck();
    fireEvent.click(screen.getByRole("button", { name: "Embeddingrun starten" }));
    await screen.findByRole("heading", { name: "Runstatus en resultaat" });
    fireEvent.click(screen.getByRole("button", { name: "LAB-runstatus vernieuwen" }));

    expect(await screen.findByText("Laatst bevestigde runstatus wordt getoond")).toBeInTheDocument();
    expect(screen.getByText(/DATABASE_OFFLINE · HTTP 503 · correlatie corr-17/)).toBeInTheDocument();
    expect(screen.getByText(/De LAB-service gaf HTTP 503 terug/)).toBeInTheDocument();
    expect(screen.queryByText("synthetic response detail")).not.toBeInTheDocument();
    expect(screen.getByText("aanvaard", { selector: ".status-chip" })).toBeInTheDocument();
  });

  it("does not call operator execution APIs from a viewer session", async () => {
    setup();
    const start = vi.spyOn(api, "startLabRun");
    const read = vi.spyOn(api, "labRun");
    clearOperatorCredential();
    render(<LabExecutionWorkspace role="viewer" />);
    expect(screen.getByRole("status")).toHaveTextContent("operator- of beheerderssessie is vereist");
    await waitFor(() => expect(api.deploymentCandidates).not.toHaveBeenCalled());
    expect(api.labPreflight).not.toHaveBeenCalled();
    expect(start).not.toHaveBeenCalled();
    expect(read).not.toHaveBeenCalled();
  });

  it("is reachable from the Model Lab navigation tabs", async () => {
    setup();
    render(<LabWorkspace role="operator" />);
    const executionTab = screen.getByRole("tab", { name: "Uitvoering door operator" });
    expect(executionTab).toHaveAttribute("aria-selected", "false");
    fireEvent.click(executionTab);
    await screen.findByLabelText("Embedding-kandidaat");
    expect(screen.getByRole("tab", { name: "Uitvoering door operator" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("heading", { name: "Uitvoering door operator" })).toBeInTheDocument();
  });
});
