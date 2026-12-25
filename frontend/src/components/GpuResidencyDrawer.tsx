import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, Cpu, Gauge, X } from "lucide-react";

import { capabilityLabel } from "../lib/user-language";
import { formatGpuBytes, gpuEvidence, matchingGpuBudget } from "../lib/gpu-evidence";
import { GpuCapacityEvidence, useGpuEvidenceTime } from "./GpuCapacityEvidence";
import type { ProjectWorkspaceView } from "../model-management-types";
import type { RouteKey } from "../navigation";
import type { AcceleratorState, CapabilityDeployment, HardwareState, NodeState, SchedulerBudget } from "../types";
import { formatDecimal, formatDateTime } from "../lib/format";

type GpuSnapshot = {
  node: NodeState;
  accelerator: AcceleratorState;
  budget: SchedulerBudget | null;
  deployments: CapabilityDeployment[];
};

const loadedStates = new Set(["warm", "busy", "idle"]);

export function gpuSnapshots(hardware: HardwareState | null, deployments: CapabilityDeployment[], budgets: SchedulerBudget[]): GpuSnapshot[] {
  if (!hardware) return [];
  return hardware.nodes.flatMap((node) => node.accelerators.map((accelerator) => ({
    node,
    accelerator,
    budget: matchingGpuBudget(node, accelerator, budgets),
    deployments: deployments.filter((deployment) => deployment.accelerator_id === accelerator.id && deployment.compute_node_id === node.id),
  })));
}

function projectBindings(projects: ProjectWorkspaceView[], deploymentId: string) {
  return projects.flatMap((project) => project.requirements
    .filter((requirement) => requirement.deployment_id === deploymentId)
    .map((requirement) => ({
      project: project.name,
      projectKey: project.key,
      modelId: requirement.serving_model?.model_id ?? null,
      model: requirement.serving_model?.display_name ?? null,
      revision: requirement.serving_model?.resolved_commit_sha ?? null,
    })));
}

function residencyLabel(value: string): string {
  return ({ warm: "Geladen · warm", busy: "In gebruik", idle: "Geladen · inactief", loading: "Laden", draining: "Afbouwen", unloading: "Uitladen", cold: "Niet geladen", failed: "Mislukt", load_failed: "Laden mislukt" } as Record<string, string>)[value.toLowerCase()] ?? value;
}

function ResidencyRow({ deployment, projects, onNavigate }: { deployment: CapabilityDeployment; projects: ProjectWorkspaceView[]; onNavigate?: (route: RouteKey, path?: string) => void }) {
  const bindings = projectBindings(projects, deployment.id);
  const modelNames = [...new Set(bindings.map((binding) => binding.model).filter((value): value is string => Boolean(value)))];
  const modelIds = [...new Set(bindings.map((binding) => binding.modelId).filter((value): value is string => Boolean(value)))];
  const revisions = [...new Set(bindings.map((binding) => binding.revision).filter((value): value is string => Boolean(value)))];
  const projectLinks = [...new Map(bindings.map((binding) => [binding.projectKey, binding])).values()];
  const state = deployment.residency?.state ?? "unknown";
  const loaded = loadedStates.has(state.toLowerCase());
  return <li className={loaded ? "gpu-residency-row loaded" : "gpu-residency-row"}>
    <div>
      <span className={`status-pill ${loaded ? "healthy" : "attention"}`}>{residencyLabel(state)}</span>
      {modelNames.length === 1 && modelIds.length === 1 && onNavigate ? <button className="gpu-context-link" onClick={() => onNavigate("models", `#/models/${encodeURIComponent(modelIds[0])}`)}>{modelNames[0]}</button> : <strong>{modelNames.length === 1 ? modelNames[0] : "Geen eenduidige geladen modelidentiteit"}</strong>}
      <small>{capabilityLabel(deployment.capability)} · {projectLinks.length ? <>{projectLinks.map((binding) => onNavigate ? <button className="gpu-inline-link" key={binding.projectKey} onClick={() => onNavigate("projects", `#/projects/${encodeURIComponent(binding.projectKey)}`)}>{binding.project}</button> : <span key={binding.projectKey}>{binding.project}</span>).reduce<ReactNode[]>((items, item, index) => index ? [...items, " · ", item] : [item], [])}</> : "geen projectbinding gerapporteerd"}</small>
    </div>
    <dl>
      <div><dt>Geladen VRAM</dt><dd>{formatGpuBytes(deployment.residency?.measured_resident_vram_bytes)}</dd></div>
      <div><dt>Actieve aanvragen</dt><dd>{deployment.residency?.active_requests ?? "onbekend"}</dd></div>
      <div><dt>Beleid</dt><dd>{deployment.residency_policy ?? "onbekend"}</dd></div>
      <div><dt>Laatst gebruikt</dt><dd>{deployment.residency?.last_used_at ? formatDateTime(deployment.residency.last_used_at) : "niet gerapporteerd"}</dd></div>
      <div><dt>Modelversie</dt><dd><code>{revisions.length === 1 ? revisions[0] : "niet eenduidig"}</code></dd></div>
      <div><dt>Uitrol</dt><dd><code>{deployment.id}</code></dd></div>
      <div><dt>Worker</dt><dd><code>{deployment.residency?.worker_instance_id ?? "niet gerapporteerd"}</code></dd></div>
    </dl>
  </li>;
}

function GpuDrawer({ snapshot, projects, deploymentsLoaded, budgetsLoaded, now, onNavigate, onClose }: {
  snapshot: GpuSnapshot;
  projects: ProjectWorkspaceView[];
  deploymentsLoaded: boolean;
  budgetsLoaded: boolean;
  now: number;
  onNavigate?: (route: RouteKey, path?: string) => void;
  onClose: () => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const titleId = `gpu-drawer-${snapshot.accelerator.id}`;
  const loaded = snapshot.deployments.filter((deployment) => loadedStates.has((deployment.residency?.state ?? "").toLowerCase()));
  const transitional = snapshot.deployments.filter((deployment) => !loaded.includes(deployment) && !["cold", "failed", "load_failed"].includes((deployment.residency?.state ?? "").toLowerCase()));

  useEffect(() => {
    closeRef.current?.focus();
    const keydown = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [onClose]);

  return <div className="gpu-drawer-scrim" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="gpu-drawer" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <header>
        <div><span className="eyebrow">GPU-METING EN PLANNING</span><h2 id={titleId}>{snapshot.accelerator.name}</h2><p>{snapshot.node.display_name} · GPU {snapshot.accelerator.device_index} · <code>{snapshot.accelerator.device_uuid}</code></p></div>
        <button ref={closeRef} className="quiet-action" onClick={onClose} aria-label="GPU-details sluiten"><X size={16} />Sluiten</button>
      </header>

      <GpuCapacityEvidence budget={snapshot.budget} hardware={snapshot} now={now} />

      {!snapshot.budget && budgetsLoaded ? <div className="gpu-observability-note"><AlertTriangle size={16} /><span>Er is geen plannerbudget voor deze accelerator. ModelForge doet hier geen planningsclaim.</span></div> : null}
      {!budgetsLoaded ? <div className="gpu-observability-note"><AlertTriangle size={16} /><span>Plannerbudgetten zijn niet geladen; alleen rechtstreeks ontvangen node-telemetrie wordt getoond.</span></div> : null}

      <section className="gpu-residency-list-section">
        <div className="simple-section-heading"><div><span className="eyebrow">Geladen modellen</span><h3>{!deploymentsLoaded ? "Runtimegegevens niet beschikbaar" : loaded.length ? `${loaded.length} runtime${loaded.length === 1 ? "" : "s"} geladen` : "Geen geladen runtime gemeld"}</h3><p>Alleen residenties met de status warm, in gebruik of inactief gelden hier als geladen.</p></div></div>
        {loaded.length ? <ol className="gpu-residency-list">{loaded.map((deployment) => <ResidencyRow key={deployment.id} deployment={deployment} projects={projects} onNavigate={onNavigate} />)}</ol> : deploymentsLoaded ? <p className="gpu-empty">ModelForge meldt geen geladen runtime voor deze GPU.</p> : null}
      </section>

      {transitional.length ? <section className="gpu-transition-list"><span className="eyebrow">Overgangen</span><p>{transitional.map((deployment) => `${capabilityLabel(deployment.capability)} (${residencyLabel(deployment.residency?.state ?? "unknown")})${deployment.resource_envelope?.required_vram_bytes ? ` · vereist ${formatGpuBytes(deployment.resource_envelope.required_vram_bytes)}` : ""}`).join(" · ")}</p></section> : null}
      {snapshot.budget?.observed_at ? <footer>Plannersnapshot: {formatDateTime(snapshot.budget.observed_at)} · beleid <code>{snapshot.budget.policy_revision}</code></footer> : null}
    </section>
  </div>;
}

export function GpuResidencyCard({ hardware, deployments, deploymentsLoaded, budgets, budgetsLoaded, projects, onNavigate }: {
  hardware: HardwareState | null;
  deployments: CapabilityDeployment[];
  budgets: SchedulerBudget[];
  deploymentsLoaded: boolean;
  budgetsLoaded: boolean;
  projects: ProjectWorkspaceView[];
  onNavigate?: (route: RouteKey, path?: string) => void;
}) {
  const snapshots = useMemo(() => gpuSnapshots(hardware, deploymentsLoaded ? deployments : [], budgetsLoaded ? budgets : []), [hardware, deployments, deploymentsLoaded, budgets, budgetsLoaded]);
  const now = useGpuEvidenceTime();
  const [selected, setSelected] = useState<{ nodeId: string; gpuId: string; uuid: string } | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const selectedSnapshot = snapshots.find(({ node, accelerator }) => selected?.nodeId === node.id && selected.gpuId === accelerator.id && selected.uuid === accelerator.device_uuid) ?? null;
  const primary = snapshots[0] ?? null;
  const loadedCount = (primary?.deployments ?? []).filter((deployment) => loadedStates.has((deployment.residency?.state ?? "").toLowerCase())).length;

  const closeDrawer = useCallback(() => {
    triggerRef.current?.focus();
    setSelected(null);
  }, []);

  if (!primary) return <section className="gpu-card-unavailable" aria-label="GPU-capaciteit"><Cpu size={18} /><div><strong>GPU-status niet beschikbaar</strong><small>Er is nog geen acceleratorinventaris ontvangen.</small></div></section>;
  const budget = primary.budget;
  const evidence = gpuEvidence(budget, now, primary);
  const canShowPressure = evidence.plannerFree !== null;
  return <>
    <button ref={triggerRef} className="gpu-observability-card" onClick={() => setSelected({ nodeId: primary.node.id, gpuId: primary.accelerator.id, uuid: primary.accelerator.device_uuid })} aria-haspopup="dialog">
      <span className="gpu-card-icon"><Gauge size={18} /></span>
      <span><small>GPU-CAPACITEIT</small><strong>{primary.accelerator.name}</strong><em>{deploymentsLoaded ? `${loadedCount} geladen runtime${loadedCount === 1 ? "" : "s"}` : "Runtimegegevens niet beschikbaar"}{evidence.measurement ? ` · ${formatGpuBytes(evidence.measurement.used)} gebruikt${evidence.measurement.current ? "" : " (laatst gemeten)"}` : " · meting niet beschikbaar"}</em></span>
      <span className={`status-pill ${!canShowPressure || budget?.pressure ? "attention" : "healthy"}`}>{canShowPressure ? budget?.pressure_state : "Planning niet bevestigd"}</span>
    </button>
    {selectedSnapshot ? <GpuDrawer snapshot={selectedSnapshot} projects={projects} deploymentsLoaded={deploymentsLoaded} budgetsLoaded={budgetsLoaded} now={now} onNavigate={onNavigate} onClose={closeDrawer} /> : null}
  </>;
}
