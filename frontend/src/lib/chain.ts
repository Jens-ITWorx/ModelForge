/**
 * The overview's chain model: Project → AI-taak → route → model → GPU.
 *
 * One pure function derives every node, edge, lane and counter the overview shows from the
 * backend records the console already loads. Nothing here is estimated or invented: a link that
 * the backend does not report is a gap, never a guessed connection, and every number in the
 * overview (column counts, lens counts, the work list) is read from this one result.
 */
import { gpuSnapshots } from "../components/GpuResidencyDrawer";
import type { ModelChangeCase, ProjectRequirementView, ProjectWorkspaceView, ServingModelIdentity } from "../model-management-types";
import type { CapabilityDeployment, HardwareState, SchedulerBudget, ServiceClient } from "../types";
import { gpuEvidence } from "./gpu-evidence";
import { projectHealth, requirementAttention } from "./model-management";
import { blockerAction, blockerLabel, capabilityLabel, modelChangeStatusLabel, projectHealthLabel } from "./user-language";

export type ChainColumn = "project" | "task" | "route" | "model" | "gpu";
export type ChainTone = "ok" | "attention" | "blocked" | "idle" | "unknown";
export type ChainLens = "all" | "attention" | "changes" | "capacity";

export const chainColumns: ReadonlyArray<{ key: ChainColumn; label: string }> = [
  { key: "project", label: "Projecten" },
  { key: "task", label: "AI-taken" },
  { key: "route", label: "Routes" },
  { key: "model", label: "Modellen" },
  { key: "gpu", label: "GPU" },
];

/** A request counts as live use when the backend saw it within this window. */
export const LIVE_WINDOW_MS = 5 * 60_000;

const TERMINAL_CHANGE_STATES = new Set(["checked", "rolled_back", "rejected"]);

export type ChainRef =
  | { kind: "project"; project: ProjectWorkspaceView }
  | { kind: "task"; project: ProjectWorkspaceView; requirement: ProjectRequirementView }
  | { kind: "route"; deploymentId: string; deployment: CapabilityDeployment | null }
  | { kind: "model"; model: ServingModelIdentity }
  | { kind: "gpu"; acceleratorId: string; snapshot: ReturnType<typeof gpuSnapshots>[number] | null };

export interface ChainNode {
  id: string;
  column: ChainColumn;
  label: string;
  detail: string;
  tone: ChainTone;
  laneIds: string[];
  live: boolean;
  /** Task nodes only: where their lane stops, and whether the next link is merely not loaded. */
  gap: ChainLane["gap"];
  unresolved: ChainLane["unresolved"];
  ref: ChainRef;
}

export interface ChainLane {
  id: string;
  projectId: string;
  projectKey: string;
  capability: string;
  path: string[];
  /** The first link the backend does not report, if the lane stops before a GPU. */
  gap: Exclude<ChainColumn, "project" | "task"> | null;
  /** The next link exists but its record is not loaded (yet), so the chain cannot be followed further. */
  unresolved: "gpu" | null;
  attention: boolean;
  /** Open model changes for this project and AI-taak, newest first. */
  changes: ModelChangeCase[];
  live: boolean;
  lastUsedAt: string | null;
}

export interface ChainEdge {
  id: string;
  from: string;
  to: string;
  laneIds: string[];
  tone: ChainTone;
  live: boolean;
}

export interface ChainModel {
  columns: Record<ChainColumn, ChainNode[]>;
  nodes: Map<string, ChainNode>;
  edges: ChainEdge[];
  lanes: ChainLane[];
  counts: {
    projects: number; tasks: number; routes: number; models: number; gpus: number;
    attention: number; changes: number; capacity: number; live: number; gaps: number; unboundRoutes: number;
  };
  /** Open changes whose project or AI-taak is not in the loaded workspace, so no lane can carry them. */
  orphanChanges: ModelChangeCase[];
}

export interface ChainInput {
  projects: ProjectWorkspaceView[];
  deployments: CapabilityDeployment[];
  deploymentsLoaded: boolean;
  hardware: HardwareState | null;
  budgets: SchedulerBudget[];
  changes: ModelChangeCase[];
  now: number;
}

export function isOpenChange(change: ModelChangeCase): boolean {
  return !change.closed_at && !TERMINAL_CHANGE_STATES.has(change.status);
}

function worst(a: ChainTone, b: ChainTone): ChainTone {
  const rank: Record<ChainTone, number> = { blocked: 4, attention: 3, unknown: 2, ok: 1, idle: 0 };
  return rank[a] >= rank[b] ? a : b;
}

function projectTone(project: ProjectWorkspaceView): ChainTone {
  const health = projectHealth(project);
  if (health === "healthy") return "ok";
  if (health === "blocked") return "blocked";
  if (health === "unavailable") return "idle";
  return "attention";
}

function taskTone(requirement: ProjectRequirementView): ChainTone {
  if (["blocked", "unavailable", "failed"].includes(requirement.state.toLowerCase())) return "blocked";
  return requirementAttention(requirement) ? "attention" : "ok";
}

const ROUTE_HEALTH: Record<string, string> = {
  healthy: "gezond", ready_on_demand: "klaar op aanvraag", degraded: "verminderd", unavailable: "niet beschikbaar", failed: "mislukt",
};
export function routeHealthLabel(health: string | null | undefined): string {
  return ROUTE_HEALTH[(health ?? "").toLowerCase()] ?? "status onbekend";
}

export function routeTone(health: string | null | undefined): ChainTone {
  switch ((health ?? "").toLowerCase()) {
    case "healthy": case "ready_on_demand": return "ok";
    case "degraded": return "attention";
    case "unavailable": case "failed": return "blocked";
    default: return "unknown";
  }
}

function pressureTone(snapshot: ReturnType<typeof gpuSnapshots>[number], now: number): ChainTone {
  const { budget } = snapshot;
  if (!budget || gpuEvidence(budget, now, snapshot).plannerFree === null) return "unknown";
  if (budget.pressure_state === "CRITICAL") return "blocked";
  if (budget.pressure_state === "HIGH" || budget.pressure_state === "ELEVATED") return "attention";
  return "ok";
}

function recent(at: string | null | undefined, now: number): boolean {
  if (!at) return false;
  const time = Date.parse(at);
  return Number.isFinite(time) && now - time >= 0 && now - time <= LIVE_WINDOW_MS;
}

export function latest(values: Array<string | null | undefined>): string | null {
  return values.filter((value): value is string => Boolean(value) && Number.isFinite(Date.parse(value as string)))
    .sort((a, b) => Date.parse(b) - Date.parse(a))[0] ?? null;
}

function clientUse(clients: ServiceClient[], capability: string): string | null {
  return latest(clients.filter((client) => client.allowed_capabilities.includes(capability)).map((client) => client.last_used_at));
}

function shortSha(value: string | null | undefined): string {
  return value ? value.slice(0, 10) : "";
}

export function buildChain(input: ChainInput): ChainModel {
  const nodes = new Map<string, ChainNode>();
  const lanes: ChainLane[] = [];
  const deploymentById = new Map(input.deployments.map((deployment) => [deployment.id, deployment]));
  // A failed poll keeps the last known routes and budgets (empty until the first load), the same data the status strip shows.
  const snapshots = gpuSnapshots(input.hardware, input.deployments, input.budgets);
  const snapshotByAccelerator = new Map(snapshots.map((snapshot) => [snapshot.accelerator.id, snapshot]));
  const openChanges = input.changes.filter(isOpenChange);
  const claimedChanges = new Set<string>();

  function upsert(partial: Omit<ChainNode, "laneIds" | "gap" | "unresolved">, laneId: string | null): ChainNode {
    const node: Omit<ChainNode, "laneIds"> = { gap: null, unresolved: null, ...partial };
    const existing = nodes.get(node.id);
    if (existing) {
      existing.tone = worst(existing.tone, node.tone);
      existing.live = existing.live || node.live;
      if (laneId && !existing.laneIds.includes(laneId)) existing.laneIds.push(laneId);
      return existing;
    }
    const created: ChainNode = { ...node, laneIds: laneId ? [laneId] : [] };
    nodes.set(created.id, created);
    return created;
  }

  for (const project of input.projects) {
    const projectNodeId = `project:${project.id}`;
    upsert({ id: projectNodeId, column: "project", label: project.name, detail: `${project.requirements.length} AI-${project.requirements.length === 1 ? "taak" : "taken"}`, tone: projectTone(project), live: false, ref: { kind: "project", project } }, null);
    for (const requirement of project.requirements) {
      const laneId = `${project.id}:${requirement.id}`;
      const deployment = requirement.deployment_id ? deploymentById.get(requirement.deployment_id) ?? null : null;
      const lastUsedAt = latest([deployment?.residency?.last_used_at, clientUse(project.clients, requirement.capability)]);
      const busy = Boolean(deployment?.residency && (deployment.residency.active_requests > 0 || deployment.residency.state.toLowerCase() === "busy"));
      const live = busy || recent(lastUsedAt, input.now);
      const changes = openChanges.filter((item) => item.project_key === project.key && item.capability === requirement.capability)
        .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
      changes.forEach((item) => claimedChanges.add(item.id));
      let unresolved: ChainLane["unresolved"] = null;
      const path: string[] = [projectNodeId];
      let gap: ChainLane["gap"] = null;

      const taskId = `task:${laneId}`;
      const taskNode = upsert({ id: taskId, column: "task", label: requirement.capability, detail: project.name, tone: taskTone(requirement), live, ref: { kind: "task", project, requirement } }, laneId);
      path.push(taskId);

      if (requirement.deployment_id) {
        const routeId = `route:${requirement.deployment_id}`;
        const health = deployment?.health_status ?? requirement.deployment_health;
        upsert({
          id: routeId, column: "route", label: `${deployment?.channel ?? requirement.channel} · ${requirement.deployment_id.slice(0, 6)}`, detail: routeHealthLabel(health),
          tone: routeTone(health), live,
          ref: { kind: "route", deploymentId: requirement.deployment_id, deployment },
        }, laneId);
        path.push(routeId);
      } else gap = "route";

      const model = requirement.serving_model ?? null;
      if (!gap && model) {
        const modelId = `model:${model.revision_id}`;
        upsert({
          id: modelId, column: "model", label: model.display_name, detail: shortSha(model.resolved_commit_sha) || model.upstream_revision,
          tone: model.artifact_availability === "local" ? "ok" : "attention", live, ref: { kind: "model", model },
        }, laneId);
        path.push(modelId);
      } else if (!gap) gap = "model";

      if (!gap && deployment) {
        const snapshot = snapshotByAccelerator.get(deployment.accelerator_id) ?? null;
        const gpuId = `gpu:${deployment.accelerator_id}`;
        upsert({
          id: gpuId, column: "gpu", label: snapshot?.accelerator.name ?? "Onbekende GPU", detail: snapshot?.node.display_name ?? deployment.compute_node_id.slice(0, 8),
          tone: snapshot ? pressureTone(snapshot, input.now) : "unknown", live, ref: { kind: "gpu", acceleratorId: deployment.accelerator_id, snapshot },
        }, laneId);
        path.push(gpuId);
      } else if (!gap && requirement.deployment_id && !deployment) {
        // The project names a route the console has not loaded: the GPU is unknown, not missing.
        unresolved = "gpu";
      } else if (!gap) gap = "gpu";

      taskNode.gap = gap;
      taskNode.unresolved = unresolved;
      nodes.get(projectNodeId)!.laneIds.push(laneId);
      if (live) nodes.get(projectNodeId)!.live = true;
      lanes.push({
        id: laneId, projectId: project.id, projectKey: project.key, capability: requirement.capability, path, gap, unresolved,
        attention: requirementAttention(requirement) || taskTone(requirement) === "blocked", changes, live, lastUsedAt,
      });
    }
  }

  // Every accelerator the inventory reports is capacity, used or not.
  for (const snapshot of snapshots) {
    upsert({
      id: `gpu:${snapshot.accelerator.id}`, column: "gpu", label: snapshot.accelerator.name, detail: snapshot.node.display_name,
      tone: pressureTone(snapshot, input.now), live: false, ref: { kind: "gpu", acceleratorId: snapshot.accelerator.id, snapshot },
    }, null);
  }

  const edgeMap = new Map<string, ChainEdge>();
  for (const lane of lanes) {
    for (let index = 1; index < lane.path.length; index += 1) {
      const from = lane.path[index - 1]!;
      const to = lane.path[index]!;
      const id = `${from}→${to}`;
      const tone = lane.attention ? "attention" : nodes.get(to)!.tone;
      const edge = edgeMap.get(id);
      if (edge) { edge.laneIds.push(lane.id); edge.tone = worst(edge.tone, tone); edge.live = edge.live || lane.live; }
      else edgeMap.set(id, { id, from, to, laneIds: [lane.id], tone, live: lane.live });
    }
  }

  const columns = { project: [], task: [], route: [], model: [], gpu: [] } as Record<ChainColumn, ChainNode[]>;
  for (const node of nodes.values()) columns[node.column].push(node);
  const boundRoutes = new Set(columns.route.map((node) => node.id.slice("route:".length)));

  const model: ChainModel = {
    columns,
    nodes,
    edges: [...edgeMap.values()],
    lanes,
    counts: {
      projects: columns.project.length,
      tasks: columns.task.length,
      routes: columns.route.length,
      models: columns.model.length,
      gpus: columns.gpu.length,
      attention: 0,
      changes: 0,
      capacity: 0,
      live: lanes.filter((lane) => lane.live).length,
      gaps: lanes.filter((lane) => lane.gap).length,
      unboundRoutes: input.deploymentsLoaded || input.deployments.length ? input.deployments.filter((deployment) => !boundRoutes.has(deployment.id)).length : 0,
    },
    orphanChanges: openChanges.filter((change) => !claimedChanges.has(change.id)),
  };
  // Lens counters are the size of the very set a lens highlights, so a count can never disagree
  // with what the map shows under that lens.
  model.counts.attention = lensLaneIds(model, "attention")!.size;
  model.counts.changes = lensLaneIds(model, "changes")!.size;
  model.counts.capacity = lensLaneIds(model, "capacity")!.size;
  return model;
}

/** Lanes a lens puts in focus; `null` means the lens does not dim anything. */
export function lensLaneIds(model: ChainModel, lens: ChainLens): Set<string> | null {
  if (lens === "all") return null;
  if (lens === "attention") return new Set(model.lanes.filter((lane) => lane.attention || lane.gap).map((lane) => lane.id));
  if (lens === "changes") return new Set(model.lanes.filter((lane) => lane.changes.length).map((lane) => lane.id));
  return new Set(model.lanes.filter((lane) => lane.path.some((id) => id.startsWith("gpu:"))).map((lane) => lane.id));
}

export type WorkItemKind = "attention" | "project" | "change" | "update";
export interface WorkItem {
  id: string;
  kind: WorkItemKind;
  /** What to do, as an action. */
  title: string;
  /** Where: project · AI-taak, or the model. */
  context: string;
  /** Why, shown on hover and focus. */
  detail: string;
  hash: string;
  laneIds: string[];
}

const GAP_ACTION = { route: "Route kiezen", model: "Model koppelen", gpu: "GPU toewijzen" } as const;
const GAP_REASON = { route: "Er is geen route aan deze AI-taak gekoppeld.", model: "De route meldt geen actief model.", gpu: "De route meldt geen GPU." } as const;

/** The first thing to do for a lane that needs attention, in the order an operator would fix it. */
export function laneAction(lane: ChainLane, requirement: ProjectRequirementView): { title: string; detail: string } {
  const blocker = requirement.blockers[0];
  if (blocker) return { title: blockerAction(blocker), detail: blockerLabel(blocker) };
  if (lane.gap) return { title: GAP_ACTION[lane.gap], detail: GAP_REASON[lane.gap] };
  if (!requirement.credential_ready) return { title: "Applicatietoegang instellen", detail: "De applicatie heeft nog geen geldige toegangssleutel." };
  if (!requirement.connectivity_checked_at) return { title: "Verbinding controleren", detail: "De verbinding met de applicatie is nog niet gecontroleerd." };
  if (!requirement.capability_checked_at) return { title: "Functionele test uitvoeren", detail: "Voer één echte test uit om te bevestigen dat deze taak werkt." };
  return { title: "Taak herstellen", detail: "Deze AI-taak meldt dat ze niet werkt." };
}

/**
 * The overview's work list, built from the chain itself: one attention item per lane the
 * Aandacht lens highlights, one change item per lane the Wijzigingen lens highlights, so the
 * list and the lens badges always count the same lanes. Items that cannot sit on a lane
 * (a project without AI-taken, a change outside the loaded workspace, a model update) follow.
 */
export function buildWorkList(model: ChainModel, projects: ProjectWorkspaceView[], updates: Array<{ id: string; model_id: string }>, modelName: (modelId: string) => string | null): WorkItem[] {
  const items: WorkItem[] = [];
  const projectById = new Map(projects.map((project) => [project.id, project]));
  const attentionLanes = lensLaneIds(model, "attention")!;
  for (const lane of model.lanes) {
    if (!attentionLanes.has(lane.id)) continue;
    const project = projectById.get(lane.projectId);
    const requirement = project?.requirements.find((item) => `${project.id}:${item.id}` === lane.id);
    if (!project || !requirement) continue;
    const action = laneAction(lane, requirement);
    items.push({ id: `attention:${lane.id}`, kind: "attention", ...action, context: `${project.name} · ${capabilityLabel(lane.capability)}`, hash: `#/projects/${encodeURIComponent(project.key)}`, laneIds: [lane.id] });
  }
  for (const project of projects) {
    const health = projectHealth(project);
    if (project.requirements.length && project.active) continue;
    if (health === "healthy") continue;
    items.push({ id: `project:${project.id}`, kind: "project", title: project.active ? "AI-taak toevoegen" : "Project activeren", context: project.name,
      detail: projectHealthLabel(health), hash: `#/projects/${encodeURIComponent(project.key)}`, laneIds: [] });
  }
  for (const lane of model.lanes) {
    const [change, ...others] = lane.changes;
    if (!change) continue;
    items.push({ id: `change:${lane.id}`, kind: "change", title: modelChangeStatusLabel(change.status),
      context: `${change.project_name} · ${capabilityLabel(change.capability)}${others.length ? ` · +${others.length}` : ""}`,
      detail: others.length ? `${change.next_action} (${others.length + 1} lopende wijzigingen)` : change.next_action, hash: `#/changes/${change.id}`, laneIds: [lane.id] });
  }
  for (const change of model.orphanChanges) {
    items.push({ id: `change:${change.id}`, kind: "change", title: modelChangeStatusLabel(change.status), context: `${change.project_name} · ${capabilityLabel(change.capability)}`,
      detail: `${change.next_action} Deze taak staat niet in de geladen projecten.`, hash: `#/changes/${change.id}`, laneIds: [] });
  }
  for (const update of updates) {
    const laneIds = model.lanes.filter((lane) => lane.path.some((id) => {
      const node = model.nodes.get(id);
      return node?.ref.kind === "model" && node.ref.model.model_id === update.model_id;
    })).map((lane) => lane.id);
    const chainModel = [...model.columns.model].find((node) => node.ref.kind === "model" && node.ref.model.model_id === update.model_id);
    items.push({ id: `update:${update.id}`, kind: "update", title: "Nieuwe versie beschikbaar", context: modelName(update.model_id) ?? chainModel?.label ?? "Onbekend model",
      detail: "Nog niet getest en niet actief.", hash: "#/updates", laneIds });
  }
  return items;
}
