import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PortfolioWorkspace } from "./PortfolioWorkspace";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const inventory = {
  repositories: [
    {
      id: "portfolio-repository-1",
      project_key: "examplerag",
      project_name: "ExampleRAG",
      project_id: "project-1",
      source_system: "gitea",
      external_repository_id: "17",
      slug: "apps/examplerag",
      default_branch: "main",
      head_sha: "a".repeat(40),
      classification: "local_model",
      code_evidence: [{ path: "src/embed.py", signal: "inference_callsite", capabilities: ["rag.embedding@1"] }],
      runtime_evidence: [{
        component: "examplerag-api",
        state: "running",
        observed_at: "2026-09-23T09:45:00Z",
        observation_source: "health_probe",
        git_revision: "a".repeat(40),
        image_digest: `sha256:${"b".repeat(64)}`,
      }],
      observed_at: "2026-09-23T10:00:00Z",
      snapshot_id: "gitea-snapshot-42",
      snapshot_digest: "c".repeat(64),
      pending_head_sha: "d".repeat(40),
      pending_default_branch: "main",
      pending_project_key: "examplerag",
      pending_classification: "local_model",
      pending_code_evidence: [{ path: "src/embed.py", signal: "capability_client", capabilities: ["rag.embedding@1"] }],
      pending_observed_at: "2026-09-23T10:05:00Z",
      pending_snapshot_id: "gitea-snapshot-43",
      pending_snapshot_digest: "e".repeat(64),
      last_seen_at: "2026-09-23T10:00:00Z",
      stale_at: null,
    },
    {
      id: "portfolio-repository-2",
      project_key: null,
      project_name: null,
      project_id: null,
      source_system: "gitea",
      external_repository_id: "18",
      slug: "labs/old-service",
      default_branch: "main",
      head_sha: "f".repeat(40),
      classification: "unknown",
      code_evidence: [],
      runtime_evidence: [{
        component: "old-service",
        state: "unknown",
        observed_at: "2026-09-22T08:00:00Z",
        observation_source: "container_inventory",
        git_revision: null,
        image_digest: null,
      }],
      observed_at: "2026-09-22T08:00:00Z",
      snapshot_id: "gitea-snapshot-41",
      snapshot_digest: "1".repeat(64),
      pending_head_sha: null,
      pending_default_branch: null,
      pending_project_key: null,
      pending_classification: null,
      pending_code_evidence: [],
      pending_observed_at: null,
      pending_snapshot_id: null,
      pending_snapshot_digest: null,
      last_seen_at: "2026-09-22T08:00:00Z",
      stale_at: "2026-09-23T10:00:00Z",
    },
  ],
};

describe("Portfolio reconciliation workspace", () => {
  it("shows source and runtime evidence, project linkage, stale state, and pending head review", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify(inventory), { status: 200 }))));
    render(<PortfolioWorkspace />);

    expect(await screen.findByRole("heading", { name: "apps/examplerag" })).toBeInTheDocument();
    expect(screen.getAllByText("Head-beoordeling in afwachting")).toHaveLength(2);
    expect(screen.getByText("Verouderde waarneming")).toBeInTheDocument();
    expect(screen.getByText("Gekoppeld aan ExampleRAG (examplerag)")).toBeInTheDocument();
    expect(screen.getByText("Niet gekoppeld")).toBeInTheDocument();
    expect(screen.getByText("gitea-snapshot-42")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Broncodebewijs (1)"));
    fireEvent.click(screen.getAllByText("Runtimewaarnemingen (1)")[0]);
    fireEvent.click(screen.getByText("Wachtend broncodebewijs (1)"));
    expect(screen.getAllByText("src/embed.py")).toHaveLength(2);
    expect(screen.getAllByText(/rag\.embedding@1/)).toHaveLength(2);
    expect(screen.getByText("examplerag-api")).toBeInTheDocument();
    expect(screen.getByText(/gezondheidscontrole · running/i)).toBeInTheDocument();
    expect(screen.getByText("d".repeat(40))).toBeInTheDocument();
    expect(screen.getByText(/In afwachting van de exacte aanvaarde bronsnapshot/i)).toBeInTheDocument();
  });

  it("refreshes saved inventory with GET and never posts a fabricated source snapshot", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ repositories: [] }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(inventory), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<PortfolioWorkspace />);

    expect(await screen.findByText(/Er zijn geen repositorywaarnemingen geregistreerd/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Opgeslagen inventaris vernieuwen" }));
    expect(await screen.findByRole("heading", { name: "apps/examplerag" })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/v1/portfolio");
    for (const [, init] of fetchMock.mock.calls) expect(init?.method ?? "GET").toBe("GET");
    expect(screen.queryByRole("button", { name: /reconcile|accept head/i })).not.toBeInTheDocument();
  });

  it("announces inventory failures and allows a clean retry", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ error: { message: "Portfolio service unavailable" } }), { status: 503 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ repositories: [] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<PortfolioWorkspace />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Portfolio service unavailable");
    fireEvent.click(screen.getByRole("button", { name: "Portfolio-inventaris opnieuw proberen" }));
    expect(await screen.findByText(/Er zijn geen repositorywaarnemingen geregistreerd/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });
});
