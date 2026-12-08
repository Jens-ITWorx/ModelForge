import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { CapabilityContractRecord, CapabilityEstate } from "../types";
import { CapabilityDetails } from "./CapabilityDetails";

afterEach(cleanup);

describe("model access serving identity", () => {
  it("shows the concrete model and revision that back a stable capability", () => {
    const contract = {
      key: "rag.embedding",
      version: 1,
      description: "Embedding contract",
      stable_deployment: {},
      contract: {
        capability: "rag.embedding",
        version: 1,
        description: "Embedding contract",
        modalities: { input: ["text"], output: ["vector"] },
        upgrade_class: "requires_reindex",
        vector: { dimensionality: 1024, normalized: true, cross_deployment_compatible: false },
        slo: {},
        privacy: { classification: "private", allow_persistence: false, allow_logging_payloads: false, allow_network_egress: false },
        resources: { accelerator_required: true, cpu_fallback_allowed: false },
        fallback: { allowed: false, mode: "none" },
        production_priority: "production",
        default_residency: "keep_warm",
        estate: { category: "RAG", purpose: "project retrieval", stability: "stable", resource_class: "MEDIUM", evaluation_type: "retrieval", consumers: ["examplerag"] },
      },
    } as CapabilityContractRecord;
    const estate = {
      capability: "rag.embedding",
      version: 1,
      category: "RAG",
      purpose: "project retrieval",
      declared_stability: "stable",
      operational_state: "healthy",
      current_deployment_id: "deployment-1",
      model: "BAAI/bge-m3",
      revision: "1234567890abcdef1234567890abcdef12345678",
      runtime: "sentence-transformers",
      node: "gpu_node",
      resource_class: "MEDIUM",
      measured_required_vram_bytes: 1024,
      consumers: ["examplerag"],
      privacy_class: "private",
      evaluation_type: "retrieval",
      evaluation_state: "passed",
    } as CapabilityEstate;

    render(<CapabilityDetails contracts={[contract]} deployments={[]} estate={[estate]} />);
    expect(screen.getByText(/Serving model:/)).toHaveTextContent("BAAI/bge-m3");
    fireEvent.click(screen.getByRole("button", { name: "Inspect rag.embedding@1" }));
    expect(screen.getByRole("region", { name: "Details for rag.embedding@1" })).toHaveTextContent("BAAI/bge-m3");
    expect(screen.getByRole("region", { name: "Details for rag.embedding@1" })).toHaveTextContent("1234567890abcdef");
  });
});
