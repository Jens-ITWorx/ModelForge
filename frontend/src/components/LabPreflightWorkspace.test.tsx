import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, clearOperatorCredential, setOperatorCredential } from "../lib/api";
import type { DeploymentCandidate, ExecutionApproval, HardwareState, LabCapability, LabPreflightRequest, LabPreflightResponse, RuntimeProbe, RuntimeProfile } from "../types";
import { LabPreflightWorkspace } from "./LabPreflightWorkspace";

const modalities = { "rag.embedding": "embedding", "rag.reranking": "reranking", "document.ocr": "document", "vision.embedding": "vision", "speech.transcription": "audio" };
function response(body: LabPreflightRequest): LabPreflightResponse {
  return { input_summary: { sha256: "a".repeat(64), item_count: 1, encoded_bytes: 100 }, limits: body.limits,
    binding: { ...body.target, capability: body.input.capability, contract_version: 1, compatibility_assessment_id: "assessment-1", runtime_probe_id: "probe-1", runtime_profile_fingerprint: "b".repeat(64), assessment_fingerprint: "c".repeat(64), approval_evidence_fingerprint: "d".repeat(64), probe_environment_fingerprint: "e".repeat(64), accelerator_id: "gpu-1" },
    blockers: [], checks_passed: true, execution_started: false, permission_granted: false };
}
function setup(capability: LabCapability = "rag.embedding") {
  const profile = { id: "profile-1", artifact_set_id: "artifact-1", name: "Selected profile", modality: modalities[capability], fingerprint: "f".repeat(64) } as RuntimeProfile;
  const candidate = { id: "candidate-1", artifact_set_id: "artifact-1", runtime_profile_id: "profile-1", compute_node_id: "node-1", compatibility_assessment_id: "assessment-1", runtime_probe_id: "probe-1", channel: "lab", status: "lab_ready", production: false } as DeploymentCandidate;
  const approval = { id: "approval-1", artifact_set_id: "artifact-1", scope: "lab_execution", status: "approved", stale: false, evidence_fingerprint: "e".repeat(64), reason: "sensitive reason" } as ExecutionApproval;
  const probe = { id: "probe-1", execution_approval_id: "approval-1" } as RuntimeProbe;
  const fixtures = { profiles: [profile], candidates: [candidate], approvals: [approval], probes: [probe], hardware: { overview: {}, nodes: [{ id: "node-1", display_name: "Selected node", liveness: "online" }] } as HardwareState };
  vi.spyOn(api, "runtimeProfiles").mockImplementation(async () => fixtures.profiles);
  vi.spyOn(api, "deploymentCandidates").mockImplementation(async () => fixtures.candidates);
  vi.spyOn(api, "executionApprovals").mockImplementation(async () => fixtures.approvals);
  vi.spyOn(api, "runtimeProbes").mockImplementation(async () => fixtures.probes);
  vi.spyOn(api, "hardware").mockImplementation(async () => fixtures.hardware);
  const check = vi.spyOn(api, "labPreflight").mockImplementation(async body => response(body));
  return { fixtures, check };
}
async function select(capability: LabCapability = "rag.embedding", id = "candidate-1") {
  await screen.findByRole("button", { name: "LAB-bewijs vernieuwen" });
  fireEvent.change(screen.getByLabelText("LAB-capability"), { target: { value: capability } });
  fireEvent.change(screen.getByLabelText("LAB-kandidaat"), { target: { value: id } });
  fireEvent.change(screen.getByLabelText("LAB-uitvoeringsgoedkeuring"), { target: { value: "approval-1" } });
}
const deferred = <T,>() => { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; };
async function refresh() { await act(async () => { fireEvent.click(screen.getByRole("button", { name: "LAB-bewijs vernieuwen" })); }); }
beforeEach(() => { setOperatorCredential("synthetic-test-only"); localStorage.clear(); sessionStorage.clear(); });
afterEach(() => { cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe("Lab preflight Console", () => {
  it("starts with explicit blank selectors and binds only chosen exact IDs", async () => {
    const { fixtures, check } = setup(); fixtures.candidates.unshift({ ...fixtures.candidates[0], id: "candidate-other" });
    render(<LabPreflightWorkspace role="operator" />);
    expect(screen.getByLabelText("LAB-capability")).toHaveValue("");
    expect(screen.getByLabelText("LAB-kandidaat")).toHaveValue("");
    expect(screen.getByLabelText("LAB-uitvoeringsgoedkeuring")).toHaveValue("");
    await select();
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "private sample" } });
    fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" }));
    await screen.findByText("Momentopnamecontroles geslaagd");
    expect(check).toHaveBeenCalledWith({ target: { deployment_candidate_id: "candidate-1", artifact_set_id: "artifact-1", runtime_profile_id: "profile-1", compute_node_id: "node-1", execution_approval_id: "approval-1" }, contract_version: 1,
      input: { capability: "rag.embedding", payload: { input: "private sample", input_type: "raw" } }, limits: { timeout_seconds: 60, queue_timeout_seconds: 10, retention_seconds: 300, max_output_bytes: 65536, concurrency: 1 } });
    expect(screen.queryByText("sensitive reason")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Preflight-resultaat")).not.toHaveTextContent("private sample");
    expect(localStorage.length).toBe(0); expect(sessionStorage.length).toBe(0);
    expect(screen.queryByRole("button", { name: /start|run inference/i })).not.toBeInTheDocument();
    expect(screen.getByText(/Er is geen inferentie uitgevoerd/)).toBeInTheDocument();
  });
  it("creates typed reranking documents with bounded top_n", async () => {
    const { check } = setup("rag.reranking"); render(<LabPreflightWorkspace role="admin" />); await select("rag.reranking");
    fireEvent.change(screen.getByLabelText("Rankingquery"), { target: { value: "query" } });
    fireEvent.change(screen.getByLabelText(/Documenten, één per regel/), { target: { value: "first\n\nsecond" } });
    fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" }));
    await waitFor(() => expect(check).toHaveBeenCalled());
    expect(check.mock.calls[0][0].input).toEqual({ capability: "rag.reranking", payload: { query: "query", documents: [{ id: "document-1", text: "first" }, { id: "document-2", text: "second" }], top_n: 2 } });
  });
  it.each(["document.ocr", "vision.embedding", "speech.transcription"] as const)("encodes a small %s file in memory", async capability => {
    const { check } = setup(capability); render(<LabPreflightWorkspace role="operator" />); await select(capability);
    if (capability === "vision.embedding") fireEvent.change(screen.getByLabelText("Type visuele invoer"), { target: { value: "image" } });
    const audio = capability === "speech.transcription";
    fireEvent.change(screen.getByLabelText(audio ? /WAV-audiovoorbeeld/ : /Afbeeldingsvoorbeeld/), { target: { files: [new File(["sample"], audio ? "sample.wav" : "sample.png", { type: audio ? "audio/wav" : "image/png" })] } });
    await screen.findByText(/Voorbeeld geladen:/);
    fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" }));
    await waitFor(() => expect(check).toHaveBeenCalled());
    const expected = capability === "document.ocr" ? { content_base64: "c2FtcGxl", media_type: "image/png", language_hint: "auto" } : capability === "vision.embedding" ? { items: [{ image_base64: "c2FtcGxl", media_type: "image/png" }] } : { audio_base64: "c2FtcGxl", media_type: "audio/wav", language: "auto" };
    expect(check.mock.calls[0][0].input).toEqual({ capability, payload: expected });
  });
  it("checks a visual text item without an image", async () => {
    const { check } = setup("vision.embedding"); render(<LabPreflightWorkspace role="operator" />); await select("vision.embedding");
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "visual description" } });
    fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" }));
    await waitFor(() => expect(check).toHaveBeenCalled());
    expect(check.mock.calls[0][0].input).toEqual({ capability: "vision.embedding", payload: { items: [{ text: "visual description" }] } });
  });
  it("retains exact selection and input on reorder but clears when target disappears", async () => {
    const { fixtures } = setup(); fixtures.candidates.push({ ...fixtures.candidates[0], id: "candidate-other" });
    render(<LabPreflightWorkspace role="operator" />); await select();
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "keep me" } });
    fixtures.candidates = [...fixtures.candidates].reverse(); await refresh();
    expect(screen.getByLabelText("LAB-kandidaat")).toHaveValue("candidate-1"); expect(screen.getByLabelText("Voorbeeldtekst")).toHaveValue("keep me");
    fixtures.candidates = fixtures.candidates.filter(item => item.id !== "candidate-1"); await refresh();
    expect(screen.getByLabelText("LAB-kandidaat")).toHaveValue(""); expect(screen.getByLabelText("Voorbeeldtekst")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Verzoek controleren" })).toBeDisabled();
  });
  it("clears content and result on target, capability or current evidence changes", async () => {
    const { fixtures } = setup(); fixtures.candidates.push({ ...fixtures.candidates[0], id: "candidate-other" });
    render(<LabPreflightWorkspace role="operator" />); await select();
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "private sample" } });
    fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" })); await screen.findByText("Momentopnamecontroles geslaagd");
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "edited" } }); expect(screen.queryByLabelText("Preflight-resultaat")).not.toBeInTheDocument();
    fixtures.profiles = [{ ...fixtures.profiles[0], fingerprint: "changed" }]; await refresh();
    expect(screen.getByLabelText("Voorbeeldtekst")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "new" } });
    fireEvent.change(screen.getByLabelText("LAB-kandidaat"), { target: { value: "candidate-other" } });
    expect(screen.getByLabelText("Voorbeeldtekst")).toHaveValue(""); expect(screen.getByLabelText("LAB-uitvoeringsgoedkeuring")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("LAB-capability"), { target: { value: "document.ocr" } });
    expect(screen.queryByLabelText("Voorbeeldtekst")).not.toBeInTheDocument();
  });
  it("defaults to viewer and refuses submission without an active session", async () => {
    const { check } = setup(); const view = render(<LabPreflightWorkspace />); await select();
    expect(screen.getByLabelText("Voorbeeldtekst")).toBeDisabled(); expect(screen.getByRole("button", { name: "Verzoek controleren" })).toBeDisabled();
    view.rerender(<LabPreflightWorkspace role="operator" />); await select();
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "sample" } });
    clearOperatorCredential(); fireEvent.submit(screen.getByRole("button", { name: "Verzoek controleren" }).closest("form")!);
    expect(check).not.toHaveBeenCalled();
  });
  it("blocks duplicate submissions and discards late responses after session replacement", async () => {
    const { check } = setup(); const pending = deferred<LabPreflightResponse>(); check.mockReturnValue(pending.promise);
    const view = render(<LabPreflightWorkspace role="operator" />); await select();
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "sample" } });
    const form = screen.getByRole("button", { name: "Verzoek controleren" }).closest("form")!;
    fireEvent.submit(form); fireEvent.submit(form); expect(check).toHaveBeenCalledTimes(1);
    setOperatorCredential("replacement-test-only"); view.rerender(<LabPreflightWorkspace role="operator" />);
    await act(async () => pending.resolve(response(check.mock.calls[0][0])));
    expect(screen.queryByLabelText("Preflight-resultaat")).not.toBeInTheDocument(); expect(screen.getByLabelText("LAB-capability")).toHaveValue("");
  });
  it("discards an old check when a different candidate is selected", async () => {
    const { fixtures, check } = setup(); fixtures.candidates.push({ ...fixtures.candidates[0], id: "candidate-other" });
    const pending = deferred<LabPreflightResponse>(); check.mockReturnValue(pending.promise);
    render(<LabPreflightWorkspace role="operator" />); await select();
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "sample" } }); fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" }));
    fireEvent.change(screen.getByLabelText("LAB-kandidaat"), { target: { value: "candidate-other" } });
    await act(async () => pending.resolve(response(check.mock.calls[0][0])));
    expect(screen.queryByLabelText("Preflight-resultaat")).not.toBeInTheDocument(); expect(screen.getByLabelText("Voorbeeldtekst")).toHaveValue("");
  });
  it("rejects oversized files before reading and ignores a late FileReader result", async () => {
    const readers: { onload: (() => void) | null; result: string; readAsDataURL: ReturnType<typeof vi.fn>; abort: ReturnType<typeof vi.fn> }[] = [];
    class Reader { onload: (() => void) | null = null; onerror = null; result = "data:image/png;base64,c2FtcGxl"; readAsDataURL = vi.fn(); abort = vi.fn(); constructor() { readers.push(this); } }
    vi.stubGlobal("FileReader", Reader);
    setup("document.ocr"); render(<LabPreflightWorkspace role="operator" />); await select("document.ocr");
    fireEvent.change(screen.getByLabelText(/Afbeeldingsvoorbeeld/), { target: { files: [new File([new Uint8Array(361 * 1024)], "large.png", { type: "image/png" })] } });
    expect(readers).toHaveLength(0); expect(screen.getByRole("alert")).toHaveTextContent("maximaal 360 KiB");
    fireEvent.change(screen.getByLabelText(/Afbeeldingsvoorbeeld/), { target: { files: [new File(["sample"], "old.png", { type: "image/png" })] } });
    expect(readers).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("LAB-capability"), { target: { value: "rag.embedding" } });
    act(() => readers[0].onload?.());
    expect(screen.queryByText(/Voorbeeld geladen:/)).not.toBeInTheDocument(); expect(readers[0].abort).toHaveBeenCalled();
  });
  it("clears input when an approval expires or is revoked", async () => {
    const { fixtures } = setup(); render(<LabPreflightWorkspace role="operator" />); await select();
    fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "sample" } });
    fixtures.approvals = [{ ...fixtures.approvals[0], revoked_at: "2026-01-01T00:00:00Z" }]; await refresh();
    expect(screen.getByLabelText("Voorbeeldtekst")).toHaveValue(""); expect(screen.getByLabelText("LAB-uitvoeringsgoedkeuring")).toHaveValue("");
  });
  it.each(["mismatch", "probe_mismatch", "assessment_mismatch", "missing_binding", "execution_claim"])("rejects an invalid %s response", async kind => {
    const { check } = setup(); check.mockImplementation(async body => {
      const value = response(body);
      if (kind === "mismatch") value.binding!.deployment_candidate_id = "other";
      else if (kind === "probe_mismatch") value.binding!.runtime_probe_id = "other";
      else if (kind === "assessment_mismatch") value.binding!.compatibility_assessment_id = "other";
      else if (kind === "missing_binding") value.binding = null;
      else (value as unknown as { execution_started: boolean }).execution_started = true;
      return value;
    });
    render(<LabPreflightWorkspace role="operator" />); await select(); fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "sample" } }); fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" }));
    await screen.findByRole("alert"); expect(screen.queryByText("Momentopnamecontroles geslaagd")).not.toBeInTheDocument();
  });
  it("explains server blockers without reflecting arbitrary failure content", async () => {
    const { check } = setup(); check.mockImplementation(async body => ({ ...response(body), checks_passed: false, blockers: ["PAYLOAD_LIMIT_EXCEEDED", "private content"] }));
    render(<LabPreflightWorkspace role="operator" />); await select(); fireEvent.change(screen.getByLabelText("Voorbeeldtekst"), { target: { value: "sample" } }); fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" }));
    await screen.findByText("Verzoek geblokkeerd"); expect(screen.getByLabelText("Preflight-resultaat")).toHaveTextContent("standaard 64 KiB"); expect(screen.getByLabelText("Preflight-resultaat")).not.toHaveTextContent("private content");
    check.mockRejectedValue(new Error("private content")); fireEvent.click(screen.getByRole("button", { name: "Verzoek controleren" }));
    await screen.findByRole("alert"); expect(screen.getByRole("alert")).not.toHaveTextContent("private content"); expect(screen.queryByLabelText("Preflight-resultaat")).not.toBeInTheDocument();
  });
});
