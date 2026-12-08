import { describe, expect, it } from "vitest";

import { credentialHealth, projectHealth, requirementAttention } from "./model-management";
import {
  blockerAction,
  blockerLabel,
  capabilityLabel,
  environmentLabel,
  gateLabel,
  hardwareFitLabel,
  modelChangeStatusLabel,
  projectHealthLabel,
} from "./user-language";
import type { ProjectWorkspaceView } from "../model-management-types";
import type { ServiceClient } from "../types";

function project(overrides: Partial<ProjectWorkspaceView> = {}): ProjectWorkspaceView {
  return {
    id: "project-1",
    key: "examplerag",
    name: "ExampleRAG",
    description: "RAG project",
    owner: "Jens",
    environment: "production",
    labels: [],
    active: true,
    requirements: [{
      id: "binding-1",
      capability: "rag.embedding@1",
      capability_contract_id: "contract-1",
      channel: "stable",
      priority: "interactive",
      migration_support: "reindex",
      deprecated: false,
      deployment_id: "deployment-1",
      deployment_health: "healthy",
      credential_ready: true,
      connectivity_checked_at: "2026-09-11T12:00:00Z",
      capability_checked_at: "2026-09-11T12:00:00Z",
      state: "ready",
      blockers: [],
      serving_model: {
        model_id: "model-1",
        model_key: "bge-m3",
        display_name: "BGE-M3",
        upstream_source: "BAAI/bge-m3",
        revision_id: "revision-1",
        upstream_revision: "main",
        resolved_commit_sha: "abc123",
        artifact_set_id: "artifact-1",
        runtime_profile_id: "runtime-1",
        compute_node_id: "node-1",
        channel: "stable",
        production: true,
        artifact_availability: "local",
      },
    }],
    clients: [],
    ...overrides,
  } as ProjectWorkspaceView;
}

describe("user-facing ModelForge language", () => {
  it("translates capability ids without exposing ModelOps jargon as the primary label", () => {
    expect(capabilityLabel("rag.embedding@1")).toBe("Tekst zoeken");
    expect(capabilityLabel("rag.reranking@1")).toBe("Zoekresultaten ordenen");
    expect(capabilityLabel("document.ocr@1")).toBe("Documenten lezen");
  });

  it("keeps environment separate from usage state", () => {
    expect(environmentLabel("production")).toBe("Productie");
    expect(projectHealthLabel("healthy")).toBe("Alles werkt");
  });

  it("projects change-case and fit states in ordinary language", () => {
    expect(modelChangeStatusLabel("source_checked")).toBe("Bron gecontroleerd");
    expect(modelChangeStatusLabel("migration_required")).toBe("Migratie nodig");
    expect(hardwareFitLabel("fits")).toBe("Past");
    expect(hardwareFitLabel("tight")).toBe("Krap");
    expect(gateLabel("clear")).toBe("Geen bekend probleem");
  });

  it("turns technical blockers into a user problem plus repair action", () => {
    const blocker = "No healthy stable deployment is available";
    expect(blockerLabel(blocker)).toContain("geen werkend model");
    expect(blockerAction(blocker)).toBe("Model kiezen");
  });
});

describe("project health projection", () => {
  it("reports a healthy project only when the task, credential and checks are ready", () => {
    expect(projectHealth(project())).toBe("healthy");
    expect(requirementAttention(project().requirements[0])).toBe(false);
  });

  it("reports attention when a stable task still needs a user action", () => {
    const value = project();
    value.requirements[0].credential_ready = false;
    value.requirements[0].blockers = ["Issue an active scoped credential"];
    expect(projectHealth(value)).toBe("attention");
    expect(requirementAttention(value.requirements[0])).toBe(true);
  });

  it("reports a blocker separately from incomplete configuration", () => {
    const blocked = project();
    blocked.requirements[0].state = "blocked";
    expect(projectHealth(blocked)).toBe("blocked");

    const incomplete = project();
    incomplete.requirements[0].connectivity_checked_at = null;
    incomplete.requirements[0].capability_checked_at = null;
    expect(projectHealth(incomplete)).toBe("incomplete");
  });
});

describe("credential health", () => {
  const base = {
    id: "client-1",
    name: "examplerag-client",
    allowed_capabilities: ["rag.embedding@1"],
    requests_per_minute: 60,
    max_concurrent_requests: 1,
    workload_priority: "interactive",
    status: "active",
    created_at: "2026-09-01T00:00:00Z",
    credential_expires_at: null,
    credential_revoked_at: null,
    last_used_at: "2026-09-11T12:00:00Z",
  } as unknown as ServiceClient;

  it("distinguishes connected, invalid and unchecked credentials", () => {
    expect(credentialHealth(base)).toBe("connected");
    expect(credentialHealth({ ...base, status: "disabled" } as ServiceClient)).toBe("invalid");
    expect(credentialHealth({ ...base, last_used_at: null } as ServiceClient)).toBe("unchecked");
  });
});
