import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AdvisorWorkspace } from "./AdvisorWorkspace";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("M7 Advisor workspace", () => {
  it("explains a deterministic hard-blocked recommendation and no production action", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify([{
      id: "recommendation-1", comparison_id: "comparison-1", project_id: "project-1",
      capability_contract_id: "contract-1", policy_id: "policy-1",
      candidate_key: "qwen-retrieval", current_embedding_space: "legacy-observed",
      candidate_embedding_space: "space-qwen", verdict: "KEEP_CURRENT", confidence: "HIGH",
      evidence_level: "A", quality_deltas: { recall_at_10: .09 }, latency_deltas: { p95_ms: 152 },
      resource_deltas: { resident_vram_bytes: 1500000000 },
      migration_impact: { class: "requires_reindex", chunks: 597 },
      security_state: { supply_chain_status: "verified" },
      key_improvements: ["recall_at_10 +0.090909"], blockers: ["critical_regression"],
      policy_snapshot: { critical_regression_hard_block: true },
      evidence_fingerprint: "a".repeat(64), status: "active",
      generated_at: "2026-08-25T15:00:00Z",
    }])))));
    render(<AdvisorWorkspace />);
    expect(await screen.findByText("Nauwelijks voordeel — huidig model behouden")).toBeInTheDocument();
    expect(screen.getByText("critical regression")).toBeInTheDocument();
    expect(screen.getByText(/Productieactie: geen/)).toBeInTheDocument();
    expect(screen.getByText(/betrouwbaarheid HOOG/)).toBeInTheDocument();
  });
});
