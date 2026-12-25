import { describe, expect, it } from "vitest";

import type { ModelChangeCase, ProjectRequirementView, ProjectWorkspaceView, ServingModelIdentity } from "../model-management-types";
import type { CapabilityDeployment, HardwareState, SchedulerBudget } from "../types";
import { buildChain, buildWorkList, lensLaneIds } from "./chain";

const NOW = Date.parse("2026-12-11T12:00:00Z");

function served(revision: string): ServingModelIdentity {
  return {
    model_id: `model-${revision}`, model_key: `key-${revision}`, display_name: `Model ${revision}`, upstream_source: "huggingface",
    revision_id: revision, upstream_revision: "main", resolved_commit_sha: "a".repeat(40), artifact_set_id: "set-1",
    runtime_profile_id: "profile-1", compute_node_id: "node-1", channel: "stable", production: true, artifact_availability: "local",
  };
}

function requirement(id: string, overrides: Partial<ProjectRequirementView> = {}): ProjectRequirementView {
  return {
    id, capability: `text.chat@${id}`, channel: "stable", priority: "normal", migration_support: "none", deprecated: false,
    deployment_id: "dep-1", deployment_health: "healthy", credential_ready: true,
    connectivity_checked_at: "2026-12-10T10:00:00Z", capability_checked_at: "2026-12-10T10:00:00Z",
    capability_check_request_id: null, state: "active", blockers: [], serving_model: served("rev-1"), ...overrides,
  };
}

function project(id: string, requirements: ProjectRequirementView[]): ProjectWorkspaceView {
  return {
    id, key: id, name: `Project ${id}`, description: "", active: true, owner: null, environment: "production", labels: [],
    source: "operator", production_eligible: true, state: "active", requirements, clients: [],
  };
}

function deployment(id: string, lastUsedAt: string | null = null): CapabilityDeployment {
  return {
    id, capability: "text.chat", contract_version: 1, deployment_candidate_id: "c", production_approval_id: null, artifact_set_id: "set-1",
    runtime_profile_id: "profile-1", compute_node_id: "node-1", accelerator_id: "gpu-1", embedding_space: null,
    resource_envelope: {} as CapabilityDeployment["resource_envelope"],
    residency: { id: "r", state: "idle", load_count: 1, active_requests: 0, measured_resident_vram_bytes: 1, external_baseline_vram_bytes: 0, health: {}, last_used_at: lastUsedAt },
    channel: "stable", status: "active", production: true, health_status: "healthy", routing_weight: 100, fallback_policy: {},
    residency_policy: "keep_warm", keep_warm_seconds: 60, max_concurrency: 1, max_queue_depth: 1, config_fingerprint: "f", provenance: {}, rollback_policy: {}, created_at: "2026-12-01T00:00:00Z",
  };
}

const hardware = {
  overview: { status: "active", inventory_state: "active", node_count: 1, accelerator_count: 1 },
  nodes: [{ id: "node-1", display_name: "GPU Node", liveness: "online", accelerators: [{ id: "gpu-1", name: "RTX 4090", device_index: 0, device_uuid: "u", status: "active", total_vram_bytes: { value: 24 } }] }],
} as unknown as HardwareState;

const budget: SchedulerBudget = {
  accelerator_id: "gpu-1", accelerator_uuid: "u", accelerator_name: "RTX 4090", compute_node_id: "node-1", node_name: "GPU Node",
  total_vram_bytes: 24, observed_used_vram_bytes: 12, observed_free_vram_bytes: 12, external_vram_bytes: 0,
  resident_vram_bytes: 12, leased_vram_bytes: 0, safety_reserve_bytes: 4, schedulable_free_vram_bytes: 8,
  pressure_state: "ELEVATED", pressure: true, attribution_confidence: "KNOWN", observation_state: "MEASURED",
  observed_at: "2026-12-11T11:59:30Z", telemetry_stale_after_seconds: 90, invariant_delta_bytes: 0, policy_revision: "policy-1",
};

function build(projects: ProjectWorkspaceView[], extra: Partial<Parameters<typeof buildChain>[0]> = {}) {
  return buildChain({ projects, deployments: [deployment("dep-1")], deploymentsLoaded: true, hardware, budgets: [budget], changes: [], now: NOW, ...extra });
}

describe("buildChain", () => {
  it("links project, task, route, model and GPU and shares nodes between lanes", () => {
    const chain = build([project("p1", [requirement("r1"), requirement("r2")])]);
    expect(chain.counts).toMatchObject({ projects: 1, tasks: 2, routes: 1, models: 1, gpus: 1, gaps: 0 });
    expect(chain.lanes.every((lane) => lane.path.length === 5)).toBe(true);
    const routeToModel = chain.edges.find((edge) => edge.from === "route:dep-1" && edge.to === "model:rev-1");
    expect(routeToModel?.laneIds).toHaveLength(2);
    expect(chain.nodes.get("gpu:gpu-1")?.tone).toBe("attention");
  });

  it("does not turn a past capacity estimate into current GPU pressure", () => {
    const chain = build([project("p1", [requirement("r1")])], { now: NOW + 120_000 });
    expect(chain.nodes.get("gpu:gpu-1")?.tone).toBe("unknown");
  });

  it("does not read a budget for a different GPU identity", () => {
    const chain = build([], { budgets: [{ ...budget, accelerator_uuid: "different" }] });
    expect(chain.nodes.get("gpu:gpu-1")?.tone).toBe("unknown");
  });

  it("stops a lane at the first link the backend does not report", () => {
    const chain = build([project("p1", [requirement("r1", { deployment_id: null, serving_model: null })])]);
    expect(chain.lanes[0]!.gap).toBe("route");
    expect(chain.lanes[0]!.path).toHaveLength(2);
    expect(chain.counts.gaps).toBe(1);
    expect(chain.counts.attention).toBe(1);
  });

  it("keeps lens counts equal to the lanes each lens highlights", () => {
    const change = { id: "c1", project_key: "p1", capability: "text.chat@r2", status: "tested", closed_at: null } as ModelChangeCase;
    const closed = { ...change, id: "c2", capability: "text.chat@r1", status: "checked" } as ModelChangeCase;
    const chain = build([project("p1", [requirement("r1"), requirement("r2", { blockers: ["credential missing"] })])], { changes: [change, closed] });
    for (const lens of ["attention", "changes", "capacity"] as const) {
      expect(chain.counts[lens]).toBe(lensLaneIds(chain, lens)!.size);
    }
    expect(chain.counts.changes).toBe(1);
    expect(chain.counts.attention).toBe(1);
    expect(lensLaneIds(chain, "all")).toBeNull();
  });

  it("marks a lane live only from real recent use", () => {
    const recent = build([project("p1", [requirement("r1")])], { deployments: [deployment("dep-1", "2026-12-11T11:58:00Z")] });
    const old = build([project("p1", [requirement("r1")])], { deployments: [deployment("dep-1", "2026-12-11T10:00:00Z")] });
    expect(recent.counts.live).toBe(1);
    expect(recent.edges.every((edge) => edge.live)).toBe(true);
    expect(old.counts.live).toBe(0);
  });

  it("lists unused GPUs as capacity and counts routes no project uses", () => {
    const chain = build([], { deployments: [deployment("dep-9")] });
    expect(chain.counts.gpus).toBe(1);
    expect(chain.nodes.get("gpu:gpu-1")?.laneIds).toEqual([]);
    expect(chain.counts.unboundRoutes).toBe(1);
  });

  it("treats a route the backend names but did not load as unresolved, not missing", () => {
    const chain = build([project("p1", [requirement("r1", { deployment_id: "dep-404" })])]);
    expect(chain.lanes[0]!.gap).toBeNull();
    expect(chain.lanes[0]!.unresolved).toBe("gpu");
    expect(chain.counts.gaps).toBe(0);
  });

  it("keeps every open change of a lane, newest first, and changes without a lane apart", () => {
    const older = { id: "c1", project_key: "p1", capability: "text.chat@r1", status: "tested", closed_at: null, updated_at: "2026-12-01T00:00:00Z" } as unknown as ModelChangeCase;
    const newer = { ...older, id: "c2", updated_at: "2026-12-10T00:00:00Z" } as unknown as ModelChangeCase;
    const orphan = { ...older, id: "c3", project_key: "gone" } as unknown as ModelChangeCase;
    const chain = build([project("p1", [requirement("r1")])], { changes: [older, newer, orphan] });
    expect(chain.lanes[0]!.changes.map((change) => change.id)).toEqual(["c2", "c1"]);
    expect(chain.orphanChanges.map((change) => change.id)).toEqual(["c3"]);
    expect(chain.counts.changes).toBe(1);
  });
});

describe("buildWorkList", () => {
  it("gives one item per lane that needs attention and names its first action", () => {
    const projects = [project("p1", [requirement("r1", { credential_ready: false }), requirement("r2")])];
    const chain = build(projects);
    const items = buildWorkList(chain, projects, [], () => null);
    expect(chain.counts.attention).toBe(1);
    const attention = items.filter((item) => item.kind === "attention");
    expect(attention).toHaveLength(chain.counts.attention);
    expect(attention[0]!.laneIds).toEqual(["p1:r1"]);
    expect(attention[0]!.title).toBe("Applicatietoegang instellen");
  });

  it("asks for a first AI-taak on a project without requirements", () => {
    const empty = project("p2", []);
    const chain = build([empty]);
    const items = buildWorkList(chain, [empty], [], () => null);
    expect(items.some((item) => item.kind === "project" && item.title === "AI-taak toevoegen")).toBe(true);
  });
});
