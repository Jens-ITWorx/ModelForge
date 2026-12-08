import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PromotionGate } from "./PromotionGate";
import { api, ApiError, clearOperatorCredential, operatorCredentialReference, setOperatorCredential } from "../lib/api";
import type { CapabilityDeployment, DeploymentCandidate, ProductionApproval, RuntimeProfile } from "../types";
const candidate = (id: string): DeploymentCandidate => ({ id, artifact_set_id: `artifact-${id}`, runtime_profile_id: `profile-${id}`, compute_node_id: `node-${id}`, compatibility_assessment_id: `assessment-${id}`, runtime_probe_id: `probe-${id}`, status: "lab_ready", channel: "lab", production: false, health_contract: {}, measured_resources: {}, created_at: "2026-09-08T00:00:00Z" });
const profile = (id: string): RuntimeProfile => ({ id: `profile-${id}`, name: `Profile ${id}`, artifact_set_id: `artifact-${id}`, modality: "embedding", fingerprint: `fingerprint-${id}` } as RuntimeProfile);
const approval = (id: string, target = "B"): ProductionApproval => ({ id, deployment_candidate_id: target, artifact_set_id: `artifact-${target}`, runtime_profile_id: `profile-${target}`, compute_node_id: `node-${target}`, status: "approved", stale: false } as ProductionApproval);
const base = () => ({ candidates: [candidate("A"), candidate("B")], profiles: [profile("A"), profile("B")], deployments: [] as CapabilityDeployment[], approvals: [] as ProductionApproval[], token: operatorCredentialReference(), onChanged: vi.fn(async () => {}) });
const choose = (value = "B") => fireEvent.change(screen.getByLabelText("Candidate binding"), { target: { value } });
const review = () => { screen.getAllByRole("checkbox").forEach(box => fireEvent.click(box)); fireEvent.change(screen.getByLabelText("Reviewed license identifier"), { target: { value: "Apache-2.0" } }); };
const approveButton = () => screen.getByRole("button", { name: "1. Record reviewed approval" });
const promoteButton = () => screen.getByRole("button", { name: "2. Promote exact binding" });
beforeEach(() => { setOperatorCredential("disposable-test-admin"); vi.spyOn(api, "approveProduction").mockResolvedValue(approval("new")); vi.spyOn(api, "promoteCandidate").mockResolvedValue({} as CapabilityDeployment); });
afterEach(() => { cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); });
describe("Exact binding production gate", () => {
  it("requires explicit selection and submits B with the fixed contract", async () => {
    render(<PromotionGate {...base()} />); expect(approveButton()).toBeDisabled(); expect(promoteButton()).toBeDisabled();
    choose(); review(); fireEvent.click(approveButton()); await act(async () => {});
    expect(api.approveProduction).toHaveBeenCalledWith("B", expect.objectContaining({ capability: "rag.embedding", contract_version: 1, deployment_config: { capability: "rag.embedding@1", max_concurrency: 1 } }), operatorCredentialReference());
  });
  it("preserves reviewed B on reorder but clears everything when selecting A", () => {
    const props = base(); const view = render(<PromotionGate {...props} />); choose(); review();
    view.rerender(<PromotionGate {...props} candidates={[candidate("B"), candidate("A")]} />); expect(approveButton()).toBeEnabled();
    choose("A"); expect(screen.getByLabelText("Reviewed license identifier")).toHaveValue(""); expect(screen.getAllByRole("checkbox").every(box => !(box as HTMLInputElement).checked)).toBe(true); fireEvent.click(approveButton()); expect(api.approveProduction).not.toHaveBeenCalled();
  });
  it.each(["artifact_set_id", "runtime_profile_id", "compute_node_id", "runtime_probe_id", "compatibility_assessment_id"] as const)("clears review when %s changes under the same candidate ID", key => {
    const props = base(); const view = render(<PromotionGate {...props} />); choose(); review();
    view.rerender(<PromotionGate {...props} candidates={[candidate("A"), { ...candidate("B"), [key]: "changed" }]} />); expect(approveButton()).toBeDisabled(); expect(screen.getByLabelText("Reviewed license identifier")).toHaveValue("");
  });
  it("clears review when the linked profile fingerprint changes", () => {
    const props = base(); const view = render(<PromotionGate {...props} />); choose(); review(); view.rerender(<PromotionGate {...props} profiles={[profile("A"), { ...profile("B"), fingerprint: "changed" }]} />); expect(approveButton()).toBeDisabled();
  });
  it("does not fall back after the selected candidate disappears", () => {
    const props = base(); const view = render(<PromotionGate {...props} />); choose(); review(); view.rerender(<PromotionGate {...props} candidates={[candidate("A")]} />); expect(screen.queryByRole("checkbox")).not.toBeInTheDocument(); expect(approveButton()).toBeDisabled(); expect(promoteButton()).toBeDisabled();
  });
  it.each([{ profiles: [] }, { profiles: [profile("A")] }, { profiles: [{ ...profile("B"), artifact_set_id: "wrong" }] }, { profiles: [{ ...profile("B"), modality: "vision" }] }])("blocks unknown, mismatched and nonembedding profile declarations", ({ profiles }) => {
    render(<PromotionGate {...base()} profiles={profiles} />); choose(); expect(approveButton()).toBeDisabled(); expect(promoteButton()).toBeDisabled(); expect(screen.getByRole("status")).toBeInTheDocument();
  });
  it.each([{ stale: true }, { revoked_at: "2026-09-08" }, { status: "pending" }, { artifact_set_id: "wrong" }, { runtime_profile_id: "wrong" }, { compute_node_id: "wrong" }, { deployment_candidate_id: "A" }])("rejects unusable approval history %j but permits new review", invalid => {
    render(<PromotionGate {...base()} approvals={[{ ...approval("bad"), ...invalid }]} />); choose(); fireEvent.change(screen.getByLabelText("Production approval"), { target: { value: "bad" } }); expect(promoteButton()).toBeDisabled(); review(); expect(approveButton()).toBeEnabled();
  });
  it("requires explicit approval ID even with multiple usable approvals", async () => {
    render(<PromotionGate {...base()} approvals={[approval("first"), approval("second")]} />); choose(); expect(promoteButton()).toBeDisabled(); fireEvent.change(screen.getByLabelText("Production approval"), { target: { value: "second" } }); fireEvent.click(promoteButton()); await act(async () => {}); expect(api.promoteCandidate).toHaveBeenCalledWith("B", expect.objectContaining({ production_approval_id: "second" }), operatorCredentialReference());
  });
  it("suppresses repeated approval requests and ignores late errors after a target change", async () => {
    let reject!: (cause: Error) => void; vi.mocked(api.approveProduction).mockImplementation(() => new Promise((_, no) => { reject = no; }));
    const props = base(); render(<PromotionGate {...props} />); choose("A"); review(); fireEvent.click(approveButton()); fireEvent.click(approveButton()); expect(api.approveProduction).toHaveBeenCalledTimes(1); choose("B"); await act(async () => reject(new Error("old target failure"))); expect(screen.queryByRole("alert")).not.toBeInTheDocument(); expect(approveButton()).toBeDisabled(); expect(props.onChanged).not.toHaveBeenCalled();
  });
  it("ignores successful late approval after selection changes", async () => {
    let resolve!: (value: ProductionApproval) => void; vi.mocked(api.approveProduction).mockImplementation(() => new Promise(yes => { resolve = yes; })); const props = base(); render(<PromotionGate {...props} />); choose("A"); review(); fireEvent.click(approveButton()); choose("B"); await act(async () => resolve(approval("late", "A"))); expect(props.onChanged).not.toHaveBeenCalled(); expect(promoteButton()).toBeDisabled();
  });
  it("blocks stable replacement but not nonstable history, including arriving stable records", () => {
    const props = { ...base(), approvals: [approval("valid")] }; const stable = { id: "stable", capability: "rag.embedding", contract_version: 1, production: true, status: "stable", deployment_candidate_id: "old", production_approval_id: "old-approval" } as CapabilityDeployment;
    const view = render(<PromotionGate {...props} deployments={[{ ...stable, status: "drained" }]} />); choose(); review(); fireEvent.change(screen.getByLabelText("Production approval"), { target: { value: "valid" } }); expect(promoteButton()).toBeEnabled(); view.rerender(<PromotionGate {...props} deployments={[stable]} />); expect(promoteButton()).toBeDisabled(); expect(approveButton()).toBeDisabled(); expect(screen.getByRole("region", { name: "Current stable deployment" })).toHaveTextContent("old-approval");
  });
  it("shows typed server race failures without fallback or retry", async () => {
    vi.mocked(api.promoteCandidate).mockRejectedValue(new ApiError("Stable exists", 409, { failure_code: "STABLE_DEPLOYMENT_EXISTS" })); render(<PromotionGate {...base()} approvals={[approval("valid")]} />); choose(); fireEvent.change(screen.getByLabelText("Production approval"), { target: { value: "valid" } }); fireEvent.click(promoteButton()); await act(async () => {}); expect(screen.getByRole("alert")).toHaveTextContent("STABLE_DEPLOYMENT_EXISTS"); expect(api.promoteCandidate).toHaveBeenCalledTimes(1);
  });
  it("suppresses duplicate promotion and isolates completion after session replacement", async () => {
    let resolve!: (value: CapabilityDeployment) => void;
    vi.mocked(api.promoteCandidate).mockImplementation(() => new Promise(yes => { resolve = yes; }));
    const props = { ...base(), approvals: [approval("valid")] }; render(<PromotionGate {...props} />); choose();
    fireEvent.change(screen.getByLabelText("Production approval"), { target: { value: "valid" } });
    fireEvent.click(promoteButton()); fireEvent.click(promoteButton()); expect(api.promoteCandidate).toHaveBeenCalledTimes(1);
    setOperatorCredential("replacement-session"); await act(async () => resolve({} as CapabilityDeployment));
    expect(props.onChanged).not.toHaveBeenCalled();
  });
  it("does not submit when the session locks or changes", () => {
    render(<PromotionGate {...base()} />); choose(); review(); clearOperatorCredential(); fireEvent.click(approveButton()); expect(api.approveProduction).not.toHaveBeenCalled();
  });
});
