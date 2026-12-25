import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearOperatorCredential, setOperatorCredential } from "../lib/api";
import { RuntimeWorkspace } from "./RuntimeWorkspace";

const profile = {
  id: "profile-1", name: "Qwen embedding BF16", runtime_environment_id: "environment-1",
  artifact_set_id: "artifact-set-1", adapter: "sentence_transformers", runtime_version: "4.1.0",
  image_digest: `sha256:${"b".repeat(64)}`, version: 1, dtype: "bfloat16", quantization: null,
  modality: "embedding", max_sequence_length: 128, batch_size: 1, concurrency: 1,
  device_policy: "cuda_required", gpu_memory_policy: {}, launch_parameters: {}, environment_variables: {},
  trust_remote_code: false, network_egress: false, fingerprint: "f".repeat(64),
  health_contract: { process: "required", runtime: "required", model: "functional_embedding_required" },
  immutable_at: "2026-08-25T00:00:00Z", created_at: "2026-08-25T00:00:00Z",
};
const environment = {
  id: "environment-1", name: "Sentence Transformers 4.1", adapter: "sentence_transformers",
  runtime_version: "4.1.0", image_repository: "modelforge-runtime-worker", image_digest: profile.image_digest,
  python_version: "3.11", cuda_runtime_version: "12.8", package_versions: {}, supported_model_types: ["qwen3"],
  supported_formats: ["safetensors"], supported_modalities: ["embedding"], network_policy: "offline_control_plane_only",
  fingerprint: "e".repeat(64), immutable_at: "2026-08-25T00:00:00Z", created_at: "2026-08-25T00:00:00Z",
};
const assessment = {
  id: "assessment-1", artifact_set_id: "artifact-set-1", runtime_profile_id: "profile-1", compute_node_id: "node-1",
  adapter: "sentence_transformers", runtime_version: "4.1.0", status: "compatible",
  static_result: {}, evidence: {}, blockers: [], warnings: [], required_approvals: ["lab_execution"],
  hardware_facts: {}, artifact_facts: { integrity_status: "verified" }, environment_fingerprint: "a".repeat(64),
  stale: false, stale_reason: null, created_at: "2026-08-25T00:00:00Z",
};
const approval = {
  id: "approval-1", artifact_set_id: "artifact-set-1", scope: "lab_execution", status: "approved",
  evidence_fingerprint: "c".repeat(64), reason: "Reviewed exact provenance", approved_by: "operator",
  approved_at: "2026-08-25T00:00:00Z", expires_at: null, revoked_at: null, stale: false,
};
const hardware = {
  overview: { status: "active", inventory_state: "active", node_count: 1, accelerator_count: 1 },
  nodes: [{ id: "node-1", display_name: "GPU Node", lab_eligible: true, liveness: "online" }],
};

const probe = {
  ...assessment, id: "probe-1", compatibility_assessment_id: assessment.id, execution_approval_id: approval.id,
  status: "completed", phase: "completed", attempt_count: 1, cancel_requested: false,
  load_result: { load_time_ms: 1250 }, health_result: {}, inference_result: { latency_ms: 18.5, output_shape: [1, 1024] },
  unload_result: {}, measured_resources: { peak_vram_bytes: 3 * 1024 ** 3 }, runtime_facts: {}, failure_code: null,
};
const candidate = { ...assessment, id: "candidate-1", runtime_probe_id: "probe-1", compatibility_assessment_id: assessment.id, channel: "lab", status: "lab_ready", production: false };
type Fixtures = { profiles: unknown[]; assessments: unknown[]; approvals: unknown[]; probes: unknown[]; candidates: unknown[]; hardware: unknown };
function mockRuntime(overrides: Partial<Fixtures> = {}) {
  const fixtures: Fixtures = { profiles: [profile], assessments: [assessment], approvals: [approval], probes: [probe], candidates: [candidate], hardware, ...overrides };
  const posts: Array<{ url: string; body: unknown }> = [];
  const controls = { fail: false, delay: null as Promise<void> | null, postDelay: null as Promise<void> | null, gets: 0 };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (init?.method === "POST") {
      posts.push({ url, body: JSON.parse(String(init.body ?? "{}")) });
      if (controls.postDelay) await controls.postDelay;
      return new Response(JSON.stringify({ ...probe, status: "queued" }), { status: 200 });
    }
    controls.gets += 1;
    const fail = controls.fail;
    let payload: unknown = [];
    if (url.endsWith("/runtime-environments")) payload = [environment];
    else if (url.endsWith("/runtime-profiles")) payload = fixtures.profiles;
    else if (url.endsWith("/compatibility-assessments")) payload = fixtures.assessments;
    else if (url.endsWith("/execution-approvals")) payload = fixtures.approvals;
    else if (url.endsWith("/runtime-probes")) payload = fixtures.probes;
    else if (url.endsWith("/deployment-candidates")) payload = fixtures.candidates;
    else if (url.endsWith("/hardware")) payload = fixtures.hardware;
    const snapshot = JSON.stringify(payload);
    if (controls.delay) await controls.delay;
    if (fail) throw new Error("Runtime offline");
    return new Response(snapshot, { status: 200 });
  }));
  return { fixtures, controls, posts };
}
function deferred() { let resolve!: () => void; const promise = new Promise<void>(done => { resolve = done; }); return { promise, resolve }; }
async function selectContext(node = "node-1") {
  await screen.findByRole("option", { name: /Qwen embedding/ });
  fireEvent.change(screen.getByLabelText("Runtimeprofiel"), { target: { value: "profile-1" } });
  fireEvent.change(screen.getByLabelText("Doelnode"), { target: { value: node } });
}
function selectGates() {
  fireEvent.change(screen.getByLabelText("Compatibiliteitsbeoordeling"), { target: { value: assessment.id } });
  fireEvent.change(screen.getByLabelText("Uitvoeringsgoedkeuring"), { target: { value: approval.id } });
}
async function refresh() { await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Runtime-bewijs vernieuwen" })); }); }
beforeEach(() => setOperatorCredential("synthetic-test-credential"));
afterEach(() => { cleanup(); clearOperatorCredential(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("Runtime exact evidence selection", () => {
  it("starts blank, requires explicit assessment and approval, and sends their exact IDs", async () => {
    const { posts } = mockRuntime(); render(<RuntimeWorkspace role="operator" />);
    await screen.findByLabelText("Runtimeprofiel");
    expect(screen.getByLabelText("Runtimeprofiel")).toHaveValue("");
    expect(screen.getByLabelText("Doelnode")).toHaveValue("");
    await selectContext();
    expect(screen.getByRole("button", { name: "Gecontroleerde probe starten" })).toBeDisabled();
    selectGates();
    fireEvent.click(screen.getByRole("button", { name: "Gecontroleerde probe starten" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual({ compatibility_assessment_id: assessment.id, execution_approval_id: approval.id, input_text: "ModelForge runtime compatibility probe" });
  });
  it("binds matrix selection to the clicked assessment, not the first row", async () => {
    const { posts } = mockRuntime({ assessments: [{ ...assessment, id: "assessment-new" }, assessment] });
    render(<RuntimeWorkspace role="operator" />); await selectContext();
    fireEvent.click(screen.getByRole("button", { name: /assessment-1 .* COMPATIBLE/ }));
    fireEvent.change(screen.getByLabelText("Uitvoeringsgoedkeuring"), { target: { value: approval.id } });
    fireEvent.click(screen.getByRole("button", { name: "Gecontroleerde probe starten" }));
    await waitFor(() => expect(posts[0].body).toMatchObject({ compatibility_assessment_id: "assessment-1" }));
  });
  it("never displays or cancels a different node's probe, or attaches its candidate", async () => {
    const second = { ...probe, id: "probe-2", compute_node_id: "node-2", status: "loading" };
    const { posts } = mockRuntime({ probes: [{ ...probe, status: "loading" }, second], hardware: { ...hardware, nodes: [...hardware.nodes, { ...hardware.nodes[0], id: "node-2", display_name: "Other" }] } });
    render(<RuntimeWorkspace role="operator" />); await selectContext();
    fireEvent.change(screen.getByLabelText("Runtime-probe"), { target: { value: "probe-1" } });
    expect(screen.getByRole("heading", { name: /Deployment-kandidaat candidate-1/ })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Doelnode"), { target: { value: "node-2" } });
    expect(screen.getByLabelText("Runtime-probe")).toHaveValue("");
    expect(screen.queryByRole("heading", { name: /Deployment-kandidaat/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Annulering van geselecteerde probe aanvragen/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Runtime-probe"), { target: { value: "probe-2" } });
    fireEvent.click(screen.getByRole("button", { name: /Annulering van geselecteerde probe aanvragen/ }));
    await waitFor(() => expect(posts[0].url).toMatch(/runtime-probes\/probe-2\/cancel$/));
  });
  it("preserves IDs across reorder and clears disappearing evidence without fallback", async () => {
    const { fixtures } = mockRuntime(); render(<RuntimeWorkspace role="operator" />); await selectContext(); selectGates();
    fireEvent.change(screen.getByLabelText("Runtime-probe"), { target: { value: "probe-1" } });
    fixtures.assessments = [{ ...assessment, id: "other-assessment" }, assessment];
    fixtures.probes = [{ ...probe, id: "other-probe" }, probe];
    await refresh();
    expect(screen.getByLabelText("Compatibiliteitsbeoordeling")).toHaveValue("assessment-1");
    expect(screen.getByLabelText("Runtime-probe")).toHaveValue("probe-1");
    fixtures.assessments = [{ ...assessment, id: "other-assessment" }]; fixtures.probes = [{ ...probe, id: "other-probe" }]; fixtures.approvals = [];
    await refresh();
    expect(screen.getByLabelText("Compatibiliteitsbeoordeling")).toHaveValue("");
    expect(screen.getByLabelText("Uitvoeringsgoedkeuring")).toHaveValue("");
    expect(screen.getByLabelText("Runtime-probe")).toHaveValue("");
  });
  it("clears admin review on profile fingerprint or assessment evidence change", async () => {
    const { fixtures } = mockRuntime(); render(<RuntimeWorkspace role="admin" />); await selectContext(); selectGates();
    expect(screen.getByLabelText("Reden van goedkeuring")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("Reden van goedkeuring"), { target: { value: "Reviewed exact bytes" } });
    fixtures.assessments = [{ ...assessment, stale: true }]; await refresh();
    expect(screen.getByLabelText("Reden van goedkeuring")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("Reden van goedkeuring"), { target: { value: "Reviewed new bytes" } });
    fixtures.profiles = [{ ...profile, fingerprint: "changed" }]; await refresh();
    expect(screen.getByLabelText("Reden van goedkeuring")).toHaveValue("");
    expect(screen.getByLabelText("Compatibiliteitsbeoordeling")).toHaveValue("");
  });
  it.each([
    { stale: true }, { status: "revoked" }, { revoked_at: "2026-01-01" }, { expires_at: "2000-01-01" }, { expires_at: "invalid" }, { scope: "production" }, { artifact_set_id: "other" },
  ])("blocks unusable execution approval %j", async change => {
    mockRuntime({ approvals: [{ ...approval, ...change }] }); render(<RuntimeWorkspace role="operator" />); await selectContext(); selectGates();
    expect(screen.getByRole("button", { name: "Gecontroleerde probe starten" })).toBeDisabled();
  });
  it.each([{ stale: true }, { status: "unknown" }, { blockers: ["GPU_UNAVAILABLE"] }, { artifact_set_id: "other" }])("blocks unusable assessment %j", async change => {
    mockRuntime({ assessments: [{ ...assessment, ...change }] }); render(<RuntimeWorkspace role="operator" />); await selectContext(); selectGates();
    expect(screen.getByRole("button", { name: "Gecontroleerde probe starten" })).toBeDisabled();
  });
  it.each(["viewer", "operator", "admin"] as const)("respects verified %s role", async role => {
    const { posts } = mockRuntime(); render(<RuntimeWorkspace role={role} />); await selectContext(); selectGates();
    expect(screen.getByRole("button", { name: "Statische beoordeling uitvoeren" }).hasAttribute("disabled")).toBe(role === "viewer");
    expect(screen.queryByRole("button", { name: "Exacte ArtifactSet goedkeuren voor LAB" }) !== null).toBe(role === "admin");
    if (role === "admin") {
      fireEvent.change(screen.getByLabelText("Goedgekeurd door"), { target: { value: "Reviewer" } });
      fireEvent.change(screen.getByLabelText("Reden van goedkeuring"), { target: { value: "Reviewed exact artifact" } });
      fireEvent.click(screen.getByRole("button", { name: "Exacte ArtifactSet goedkeuren voor LAB" }));
      await waitFor(() => expect(posts[0].body).toMatchObject({ scope: "lab_execution", approved_by: "Reviewer", reason: "Reviewed exact artifact" }));
    }
  });
  it("defaults to viewer and requires an active session even for admin", async () => {
    mockRuntime(); const view = render(<RuntimeWorkspace />); await selectContext();
    expect(screen.getByRole("button", { name: "Statische beoordeling uitvoeren" })).toBeDisabled();
    clearOperatorCredential(); view.rerender(<RuntimeWorkspace role="admin" />);
    expect(screen.getByRole("button", { name: "Statische beoordeling uitvoeren" })).toBeDisabled();
    expect(screen.queryByLabelText("Reden van goedkeuring")).not.toBeInTheDocument();
  });
  it("keeps measured probe and assessment fingerprints distinct", async () => {
    mockRuntime({ probes: [{ ...probe, environment_fingerprint: "measured-worker-facts" }] });
    render(<RuntimeWorkspace />); await selectContext();
    fireEvent.change(screen.getByLabelText("Runtime-probe"), { target: { value: "probe-1" } });
    expect(screen.getByText(/Historische probe gekoppeld aan een momenteel niet-verouderde beoordeling/)).toBeInTheDocument();
    expect(screen.getByText("Probe-omgeving").nextElementSibling).toHaveTextContent("measured-worker-facts");
  });
  it("shows pending cancellation and historical stale evidence without hiding cancel for stale approval", async () => {
    const { fixtures, posts } = mockRuntime({ probes: [{ ...probe, status: "loading" }], assessments: [{ ...assessment, stale: true }], approvals: [{ ...approval, stale: true }] });
    render(<RuntimeWorkspace role="operator" />); await selectContext();
    fireEvent.change(screen.getByLabelText("Runtime-probe"), { target: { value: "probe-1" } });
    expect(screen.getByText(/Historisch bewijs: de huidige compatibiliteit/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Annulering van geselecteerde probe aanvragen/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    fixtures.probes = [{ ...probe, status: "loading", cancel_requested: true }]; await refresh();
    expect(screen.getByText(/wacht op bevestiging van de worker/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Annulering van geselecteerde probe aanvragen/ })).toBeDisabled();
    fixtures.probes = [{ ...probe, status: "cancelled", cancel_requested: true }]; await refresh();
    expect(screen.queryByRole("button", { name: /Annulering van geselecteerde probe aanvragen/ })).not.toBeInTheDocument();
  });
  it.each(["start", "cancel"])("blocks duplicate %s mutations synchronously", async operation => {
    const pending = deferred(); const { controls, posts } = mockRuntime({ probes: [{ ...probe, status: "loading" }] });
    render(<RuntimeWorkspace role="operator" />); await selectContext(); selectGates();
    fireEvent.change(screen.getByLabelText("Runtime-probe"), { target: { value: "probe-1" } });
    controls.postDelay = pending.promise;
    const button = screen.getByRole("button", { name: operation === "start" ? "Gecontroleerde probe starten" : "Annulering van geselecteerde probe aanvragen" });
    fireEvent.click(button); fireEvent.click(button);
    expect(posts).toHaveLength(1);
    await act(async () => { pending.resolve(); });
  });
  it("drops obsolete refresh replies and clears actionable evidence when the latest load fails", async () => {
    const { fixtures, controls } = mockRuntime(); render(<RuntimeWorkspace role="operator" />); await selectContext(); selectGates();
    const delayed = deferred(); controls.delay = delayed.promise;
    fireEvent.click(screen.getByRole("button", { name: "Runtime-bewijs vernieuwen" }));
    controls.delay = null; fixtures.assessments = [{ ...assessment, stale: true }]; await refresh();
    await act(async () => { delayed.resolve(); });
    expect(screen.getByText(/Compatibiliteitsbewijs is verouderd/)).toBeInTheDocument();
    controls.fail = true; await refresh();
    expect(screen.getByRole("alert")).toHaveTextContent("Runtime offline");
    expect(screen.getByLabelText("Runtimeprofiel")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Gecontroleerde probe starten" })).toBeDisabled();
  });
  it("ignores a delayed mutation after session replacement or unmount", async () => {
    const { controls } = mockRuntime(); const view = render(<RuntimeWorkspace role="operator" />); await selectContext(); selectGates();
    const delayed = deferred(); controls.postDelay = delayed.promise;
    fireEvent.click(screen.getByRole("button", { name: "Gecontroleerde probe starten" }));
    const gets = controls.gets; setOperatorCredential("replacement-synthetic"); view.unmount();
    await act(async () => { delayed.resolve(); });
    expect(controls.gets).toBe(gets);
  });
  it("lets a slow poll complete instead of invalidating it every two seconds", async () => {
    const { controls, fixtures } = mockRuntime({ probes: [{ ...probe, status: "loading" }] }); render(<RuntimeWorkspace role="operator" />); await selectContext();
    vi.useFakeTimers();
    // Restart polling after installing the fake clock.
    fixtures.probes = [probe]; await refresh(); fixtures.probes = [{ ...probe, status: "loading" }]; await refresh();
    const delayed = deferred(); controls.delay = delayed.promise;
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    const gets = controls.gets;
    await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
    expect(controls.gets).toBe(gets);
    controls.delay = null; await act(async () => { delayed.resolve(); });
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(controls.gets).toBe(gets + 7);
  });
  it("renders returned isolation flags, measurements and candidate flags truthfully", async () => {
    mockRuntime({ profiles: [{ ...profile, trust_remote_code: true, network_egress: true }], candidates: [{ ...candidate, status: "retired", channel: "stable", production: true }] });
    render(<RuntimeWorkspace />); await selectContext();
    expect(screen.getByText("Externe code").nextElementSibling).toHaveTextContent("ja");
    fireEvent.change(screen.getByLabelText("Runtime-probe"), { target: { value: "probe-1" } });
    expect(screen.getByText("18,50 ms")).toBeInTheDocument();
    expect(screen.getByText("3,00 GiB")).toBeInTheDocument();
    expect(screen.getByText("Kandidaatstatus").nextElementSibling).toHaveTextContent("retired");
    expect(screen.getByText("Kandidaat-productievlag").nextElementSibling).toHaveTextContent("ja");
    expect(screen.getByText("Door worker gemelde vrijgave").nextElementSibling).toHaveTextContent("onbekend");
  });
});
