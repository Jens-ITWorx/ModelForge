import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import type { ProjectWorkspaceData } from "../types";
import { ProjectsWorkspace } from "./ProjectsWorkspace";

const unexpectedFetch = vi.fn(() => Promise.reject(new Error("Unexpected network request")));

beforeEach(() => {
  unexpectedFetch.mockClear();
  vi.stubGlobal("fetch", unexpectedFetch);
  vi.spyOn(api, "evaluationSuites").mockResolvedValue([]);
  vi.spyOn(api, "capabilityDeployments").mockResolvedValue([]);
  vi.spyOn(api, "capabilityExperiments").mockResolvedValue([]);
  vi.spyOn(api, "selectedComparisons").mockResolvedValue({ items: [], total: 0 });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  expect(unexpectedFetch).not.toHaveBeenCalled();
});

describe("begrijpelijk projectmodelbeheer", () => {
  it("shows purpose, concrete model and readiness before technical identities", async () => {
    const requirement = {
      id: "binding-1", capability: "rag.embedding@1", channel: "stable", priority: "interactive",
      migration_support: "reindex", deprecated: false, deployment_id: "deployment-1234567890",
      deployment_health: "healthy", credential_ready: true,
      connectivity_checked_at: "2026-09-10T10:00:00Z", capability_checked_at: "2026-09-10T10:01:00Z",
      capability_check_request_id: "request-1", state: "ready", blockers: [],
      serving_model: {
        deployment_id: "deployment-1234567890", artifact_set_id: "artifact-set-1", model_id: "model-1",
        model_key: "bge-m3", display_name: "BAAI bge-m3", upstream_source: "BAAI/bge-m3",
        revision_id: "revision-1", upstream_revision: "main",
        resolved_commit_sha: "1234567890abcdef1234567890abcdef12345678",
        runtime_profile_id: "runtime-1", compute_node_id: "node-1", channel: "stable",
        production: true, artifact_availability: "local",
      },
    };
    const project = {
      id: "project-1", key: "examplerag", name: "ExampleRAG", description: "Project model management fixture",
      owner: "Operator", environment: "production", labels: [], active: true, source: "operator",
      production_eligible: null, state: "ready", clients: [], requirements: [requirement],
    } as unknown as ProjectWorkspaceData;
    vi.spyOn(api, "projectWorkspace").mockResolvedValue([project]);

    render(<ProjectsWorkspace role="viewer" />);

    expect(await screen.findByRole("heading", { name: "ExampleRAG" })).toBeInTheDocument();
    const modelSection = screen.getByRole("region", { name: "Modellen die dit project bedienen" });
    expect(within(modelSection).getByText("Tekst zoeken")).toBeInTheDocument();
    expect(within(modelSection).getByRole("heading", { name: "BAAI bge-m3" })).toBeInTheDocument();
    expect(modelSection).toHaveTextContent("Zet tekst om in betekenisvolle vectoren voor zoeken en RAG.");
    expect(modelSection).toHaveTextContent("Klaar voor gebruik");
    expect(modelSection).toHaveTextContent("Dit model is gekoppeld en recent gecontroleerd.");

    const details = within(modelSection).getByText("Technische details").closest("details");
    expect(details).not.toHaveAttribute("open");
    expect(details).toHaveTextContent("BAAI/bge-m3");
    expect(details).toHaveTextContent("1234567890ab…");
    expect(screen.getByText("Technische koppeling en toegang").closest("details")).not.toHaveAttribute("open");
  });
});
