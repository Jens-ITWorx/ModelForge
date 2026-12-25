import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { CapabilityDetails } from "./CapabilityDetails";
import type { CapabilityContractRecord, CapabilityDeployment, CapabilityEstate } from "../types";
const modalities: Record<string, [string[], string[]]> = {
  "rag.embedding": [["text"], ["vector"]], "rag.reranking": [["text"], ["score"]],
  "document.ocr": [["image", "document"], ["text", "json"]], "vision.embedding": [["image", "text"], ["vector"]],
  "speech.transcription": [["audio"], ["text", "json"]], "assistant.reasoning": [["text"], ["text"]],
};
function contract(key = "rag.embedding", version = 1): CapabilityContractRecord {
  const [input, output] = modalities[key];
  return { key, version, description: `Description ${key}`, stable_deployment: { id: "not-authoritative" }, contract: {
    capability: key, version, description: "Declared contract", modalities: { input, output }, upgrade_class: output.includes("vector") ? "requires_reindex" : "behavioral",
    vector: output.includes("vector") ? { dimensionality: null, normalized: null, cross_deployment_compatible: false } : null,
    slo: { latency_p95_ms: 1234, availability_percent: 99, max_concurrency: 2 },
    privacy: { classification: "restricted", allow_persistence: false, allow_logging_payloads: false, allow_network_egress: false },
    resources: { accelerator_required: true, minimum_vram_mb: null, cpu_fallback_allowed: false }, fallback: { allowed: false, mode: "hard_fail", capability: null },
    production_priority: "interactive", default_residency: "load_on_demand", estate: { category: "TEXT", purpose: `Purpose ${key}`, stability: key.startsWith("assistant") ? "planned" : "experimental", resource_class: "MEDIUM", evaluation_type: "retrieval", consumers: ["consumer-one"] },
  } };
}
function deployment(id: string, key = "rag.embedding", version = 1): CapabilityDeployment {
  return { id, capability: key, contract_version: version, channel: "lab", status: "lab_ready", production: false, health_status: "degraded", deployment_candidate_id: `candidate-${id}`, artifact_set_id: `artifact-${id}`, runtime_profile_id: `profile-${id}`, compute_node_id: `node-${id}`, production_approval_id: null, execution_approval_id: null, config_fingerprint: "exact-config", provenance: {}, embedding_space: null, residency: { state: "cold", load_count: 0, active_requests: 0 }, resource_envelope: { id: `envelope-${id}`, stale: true, stale_reason: "Environment changed", required_vram_bytes: 123 } } as CapabilityDeployment;
}
const chooseContract = (key = "rag.embedding", version = 1) => fireEvent.click(screen.getByRole("button", { name: `Bekijk ${key}@${version}` }));
const chooseDeployment = (id: string) => fireEvent.click(screen.getByRole("button", { name: `Bekijk deployment ${id}` }));
afterEach(cleanup);
describe("Exact capability contract details", () => {
  it.each(Object.keys(modalities))("renders %s from declarations without guessing vector fields", key => {
    render(<CapabilityDetails contracts={[contract(key)]} deployments={[]} estate={[]} />); expect(screen.queryByRole("region", { name: `Details van ${key}@1` })).not.toBeInTheDocument(); chooseContract(key);
    const details = screen.getByRole("region", { name: `Details van ${key}@1` }); const [input, output] = modalities[key];
    expect(within(details).getByText("Invoermodaliteiten").nextElementSibling).toHaveTextContent(input.join(", ")); expect(within(details).getByText("Uitvoermodaliteiten").nextElementSibling).toHaveTextContent(output.join(", "));
    expect(within(details).getByText("Gedeclareerde afnemers").nextElementSibling).toHaveTextContent("consumer-one");
    expect(within(details).queryByRole("region", { name: "Gedeclareerd vectorcontract" }) !== null).toBe(output.includes("vector"));
    expect(within(details).getByText("SLO-doelen")).toBeInTheDocument(); expect(within(details).getByText(/geen gemeten latentie, beschikbaarheid of gezondheid/)).toBeInTheDocument();
  });
  it("requires exact key/version and deployment ID; lists stable, lab and history without hidden defaults", () => {
    const stable = { ...deployment("stable"), status: "stable", channel: "stable", production: true, health_status: "healthy" };
    const old = { ...deployment("history"), status: "drained" }; render(<CapabilityDetails contracts={[contract(), contract("rag.embedding", 2), contract("document.ocr")]} deployments={[stable, deployment("lab"), old, deployment("v2", "rag.embedding", 2), deployment("ocr", "document.ocr")]} estate={[]} />);
    chooseContract(); expect(screen.getByRole("button", { name: "Bekijk deployment stable" })).toBeInTheDocument(); expect(screen.getByRole("button", { name: "Bekijk deployment lab" })).toBeInTheDocument(); expect(screen.getByRole("button", { name: "Bekijk deployment history" })).toBeInTheDocument(); expect(screen.queryByRole("button", { name: "Bekijk deployment v2" })).not.toBeInTheDocument(); expect(screen.queryByRole("article", { name: /Deploymentdetails/ })).not.toBeInTheDocument();
    chooseDeployment("lab"); expect(screen.getByRole("article", { name: "Deploymentdetails lab" })).toHaveTextContent("candidate-lab"); chooseContract("rag.embedding", 2); expect(screen.queryByRole("article", { name: /Deploymentdetails/ })).not.toBeInTheDocument(); expect(screen.getByRole("button", { name: "Bekijk deployment v2" })).toBeInTheDocument();
  });
  it("preserves IDs across array reorder and clears missing deployment without fallback", () => {
    const props = { contracts: [contract(), contract("document.ocr")], deployments: [deployment("A"), deployment("B")], estate: [] }; const view = render(<CapabilityDetails {...props} />); chooseContract(); chooseDeployment("B");
    view.rerender(<CapabilityDetails {...props} contracts={[...props.contracts].reverse()} deployments={[...props.deployments].reverse()} />); expect(screen.getByRole("article", { name: "Deploymentdetails B" })).toBeInTheDocument();
    view.rerender(<CapabilityDetails {...props} deployments={[deployment("A")]} />); expect(screen.queryByRole("article", { name: /Deploymentdetails/ })).not.toBeInTheDocument();
    view.rerender(<CapabilityDetails {...props} contracts={[contract("document.ocr")]} />); expect(screen.queryByRole("region", { name: /Details van/ })).not.toBeInTheDocument();
  });
  it("does not select estate current deployment or backend summary implicitly", () => {
    render(<CapabilityDetails contracts={[contract()]} deployments={[deployment("summary")]} estate={[{ capability: "rag.embedding", version: 1, current_deployment_id: "summary", operational_state: "stable", evaluation_state: "completed" } as CapabilityEstate]} />); chooseContract(); expect(screen.queryByRole("article", { name: /Deploymentdetails/ })).not.toBeInTheDocument(); expect(screen.getByText("Operationele status (landschap)").nextElementSibling).toHaveTextContent("stable");
  });
  it("tracks same-contract target changes and fails closed through a missing target", () => {
    const props = { contracts: [contract(), contract("document.ocr")], deployments: [deployment("A"), deployment("B")], estate: [] };
    const view = render(<CapabilityDetails {...props} targetDeploymentId="A" />);
    expect(screen.getByRole("article", { name: "Deploymentdetails A" })).toBeInTheDocument();

    view.rerender(<CapabilityDetails {...props} targetDeploymentId="B" />);
    expect(screen.getByRole("article", { name: "Deploymentdetails B" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Bekijk deployment B" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("region", { name: "Details van rag.embedding@1" })).toBeInTheDocument();

    view.rerender(<CapabilityDetails {...props} targetDeploymentId="removed" />);
    expect(screen.queryByRole("article", { name: /Deploymentdetails/ })).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/Deployment removed is niet gevonden/i);

    view.rerender(<CapabilityDetails {...props} targetDeploymentId="A" deployments={[...props.deployments].reverse()} />);
    expect(screen.getByRole("article", { name: "Deploymentdetails A" })).toBeInTheDocument();
  });
  it("restores the exact target contract after manual contract selection and navigation away and back", () => {
    const props = { contracts: [contract(), contract("document.ocr")], deployments: [deployment("A"), deployment("B")], estate: [] };
    const view = render(<CapabilityDetails {...props} targetDeploymentId="A" />);

    chooseContract("document.ocr");
    expect(screen.getByRole("region", { name: "Details van document.ocr@1" })).toBeInTheDocument();

    view.rerender(<CapabilityDetails {...props} targetDeploymentId="B" />);
    view.rerender(<CapabilityDetails {...props} targetDeploymentId="A" />);

    expect(screen.getByRole("region", { name: "Details van rag.embedding@1" })).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Deploymentdetails A" })).toBeInTheDocument();
  });
  it("restores the exact target deployment after manual deployment selection and navigation away and back", () => {
    const props = { contracts: [contract()], deployments: [deployment("A"), deployment("B")], estate: [] };
    const view = render(<CapabilityDetails {...props} targetDeploymentId="A" />);

    chooseDeployment("B");
    expect(screen.getByRole("article", { name: "Deploymentdetails B" })).toBeInTheDocument();

    view.rerender(<CapabilityDetails {...props} targetDeploymentId="B" />);
    view.rerender(<CapabilityDetails {...props} targetDeploymentId="A" />);

    expect(screen.getByRole("article", { name: "Deploymentdetails A" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Bekijk deployment A" })).toHaveAttribute("aria-pressed", "true");
  });
  it("shows stale resources and unknown nullable evidence without fabricating approval", () => {
    render(<CapabilityDetails contracts={[contract()]} deployments={[deployment("nulls")]} estate={[]} />); chooseContract(); chooseDeployment("nulls"); const details = screen.getByRole("article", { name: "Deploymentdetails nulls" });
    for (const field of ["ID productiegoedkeuring", "ID uitvoeringsgoedkeuring", "ID runtimeprobe", "ID compatibiliteitsbeoordeling", "ID embeddingruimte"]) expect(within(details).getByText(field).nextElementSibling).toHaveTextContent("onbekend");
    expect(within(details).getByText("Envelope verouderd").nextElementSibling).toHaveTextContent("ja"); expect(within(details).getByText("Environment changed")).toBeInTheDocument(); expect(within(details).queryByText("Embeddingdimensie")).not.toBeInTheDocument();
  });
  it("shows actual embedding identity when present", () => {
    const item = { ...deployment("vector"), embedding_space: { id: "space-exact", identity_digest: "digest-exact", dimension: 1024, normalized: true, migration_class: "requires_reindex" } } as CapabilityDeployment;
    render(<CapabilityDetails contracts={[contract()]} deployments={[item]} estate={[]} />); chooseContract(); chooseDeployment("vector"); expect(screen.getByRole("article", { name: "Deploymentdetails vector" })).toHaveTextContent("space-exact");
  });
  it("removes details when declarations become unavailable", () => {
    const view = render(<CapabilityDetails contracts={[contract()]} deployments={[]} estate={[]} />); chooseContract(); view.rerender(<CapabilityDetails contracts={[]} deployments={[]} estate={[]} />); expect(screen.queryByRole("region", { name: /Details van/ })).not.toBeInTheDocument(); expect(screen.getByText(/declaraties zijn niet beschikbaar/)).toBeInTheDocument();
  });
});

