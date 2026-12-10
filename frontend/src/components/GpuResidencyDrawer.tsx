import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, Cpu, Gauge, X } from "lucide-react";

import { capabilityLabel } from "../lib/user-language";
import type { ProjectWorkspaceView } from "../model-management-types";
import type { RouteKey } from "../navigation";
import type { AcceleratorState, CapabilityDeployment, HardwareState, NodeState, SchedulerBudget } from "../types";

type GpuSnapshot = {
  node: NodeState;
  accelerator: AcceleratorState;
  budget: SchedulerBudget | null;
  deployments: CapabilityDeployment[];
};

const loadedStates = new Set(["warm", "busy", "idle"]);

export function formatGpuBytes(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return "niet beschikbaar";
  return `${(value / 1024 ** 3).toFixed(value >= 10 * 1024 ** 3 ? 1 : 2)} GiB`;
}

export function gpuSnapshots(hardware: HardwareState | null, deployments: CapabilityDeployment[], budgets: SchedulerBudget[]): GpuSnapshot[] {
  if (!hardware) return [];
  const budgetByAccelerator = new Map(budgets.map((budget) => [budget.accelerator_id, budget]));
  return hardware.nodes.flatMap((node) => node.accelerators.map((accelerator) => ({
    node,
    accelerator,
    budget: budgetByAccelerator.get(accelerator.id) ?? null,
    deployments: deployments.filter((deployment) => deployment.accelerator_id === accelerator.id),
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
  return ({ warm: "Loaded · warm", busy: "In gebruik", idle: "Loaded · idle", loading: "Laden", draining: "Afbouwen", unloading: "Uitladen", cold: "Niet geladen", failed: "Mislukt", load_failed: "Laden mislukt" } as Record<string, string>)[value.toLowerCase()] ?? value;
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
      <div><dt>Resident</dt><dd>{formatGpuBytes(deployment.residency?.measured_resident_vram_bytes)}</dd></div>
      <div><dt>Requests</dt><dd>{deployment.residency?.active_requests ?? "onbekend"}</dd></div>
      <div><dt>Policy</dt><dd>{deployment.residency_policy ?? "onbekend"}</dd></div>
      <div><dt>Laatst gebruikt</dt><dd>{deployment.residency?.last_used_at ? new Date(deployment.residency.last_used_at).toLocaleString() : "niet gerapporteerd"}</dd></div>
      <div><dt>Revision</dt><dd><code>{revisions.length === 1 ? revisions[0] : "niet eenduidig"}</code></dd></div>
      <div><dt>Deployment</dt><dd><code>{deployment.id}</code></dd></div>
      <div><dt>Worker</dt><dd><code>{deployment.residency?.worker_instance_id ?? "niet gerapporteerd"}</code></dd></div>
    </dl>
  </li>;
}

function CapacityBreakdown({ budget }: { budget: SchedulerBudget }) {
  const bytes = (value: number | null | undefined): number => typeof value === "number" && Number.isFinite(value) && value > 0 ? value : 0;
  const segments = [
    { label: "Extern / onbekend", value: bytes(budget.external_vram_bytes), className: "external" },
    { label: "ModelForge resident", value: bytes(budget.resident_vram_bytes), className: "resident" },
    { label: "Actieve leases", value: bytes(budget.leased_vram_bytes), className: "leased" },
    { label: "Safety reserve", value: bytes(budget.safety_reserve_bytes), className: "reserve" },
    { label: "Planbare vrije ruimte", value: bytes(budget.schedulable_free_vram_bytes), className: "free" },
  ];
  const reported = segments.reduce((total, segment) => total + Math.max(0, segment.value), 0);
  const scale = Math.max(bytes(budget.total_vram_bytes), reported, 1);
  return <figure className="gpu-capacity-breakdown" aria-labelledby={`gpu-capacity-${budget.accelerator_id}`}>
    <figcaption id={`gpu-capacity-${budget.accelerator_id}`}><strong>Capaciteitsverdeling</strong><span>Fysiek gebruikt: {formatGpuBytes(budget.observed_used_vram_bytes)} · attribution {budget.attribution_confidence.toLowerCase()}</span></figcaption>
    <div className="gpu-capacity-bar" aria-label="GPU-capaciteitsverdeling">{segments.filter((segment) => segment.value > 0).map((segment) => <span key={segment.label} className={segment.className} style={{ width: `${(Math.max(0, segment.value) / scale) * 100}%` }} title={`${segment.label}: ${formatGpuBytes(segment.value)}`} />)}</div>
    <dl>{segments.map((segment) => <div key={segment.label}><dt><span className={`gpu-capacity-key ${segment.className}`} />{segment.label}</dt><dd>{formatGpuBytes(segment.value)}</dd></div>)}</dl>
    {reported > budget.total_vram_bytes ? <small>De door de planner gerapporteerde categorieën overlappen; de balk is genormaliseerd en toont geen verzonnen restcategorie.</small> : <small>“ModelForge resident” is de plannerallocatie. De individuele geladen runtimeallocaties staan hieronder.</small>}
  </figure>;
}

function GpuDrawer({ snapshot, projects, deploymentsLoaded, budgetsLoaded, onNavigate, onClose }: {
  snapshot: GpuSnapshot;
  projects: ProjectWorkspaceView[];
  deploymentsLoaded: boolean;
  budgetsLoaded: boolean;
  onNavigate?: (route: RouteKey, path?: string) => void;
  onClose: () => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const titleId = `gpu-drawer-${snapshot.accelerator.id}`;
  const loaded = snapshot.deployments.filter((deployment) => loadedStates.has((deployment.residency?.state ?? "").toLowerCase()));
  const transitional = snapshot.deployments.filter((deployment) => !loaded.includes(deployment) && !["cold", "failed", "load_failed"].includes((deployment.residency?.state ?? "").toLowerCase()));
  const telemetryUsed = snapshot.accelerator.telemetry?.used_vram_bytes.value;

  useEffect(() => {
    closeRef.current?.focus();
    const keydown = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [onClose]);

  return <div className="gpu-drawer-scrim" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="gpu-drawer" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <header>
        <div><span className="eyebrow">LIVE GPU-TOEWIJZING</span><h2 id={titleId}>{snapshot.accelerator.name}</h2><p>{snapshot.node.display_name} · GPU {snapshot.accelerator.device_index} · <code>{snapshot.accelerator.device_uuid}</code></p></div>
        <button ref={closeRef} className="quiet-action" onClick={onClose} aria-label="GPU-details sluiten"><X size={16} />Sluiten</button>
      </header>

      <section className="gpu-budget-summary" aria-label="GPU-capaciteit">
        <div><span>Fysiek gebruikt</span><strong>{formatGpuBytes(snapshot.budget?.observed_used_vram_bytes ?? telemetryUsed)}</strong><small>{snapshot.budget ? "scheduler snapshot" : telemetryUsed === null || telemetryUsed === undefined ? "telemetrie niet beschikbaar" : "node telemetry"}</small></div>
        <div><span>Totaal VRAM</span><strong>{formatGpuBytes(snapshot.budget?.total_vram_bytes ?? snapshot.accelerator.total_vram_bytes.value)}</strong><small>{snapshot.budget?.pressure_state ?? snapshot.accelerator.status}</small></div>
        <div><span>ModelForge resident</span><strong>{formatGpuBytes(snapshot.budget?.resident_vram_bytes)}</strong><small>{budgetsLoaded ? `attributie ${snapshot.budget?.attribution_confidence?.toLowerCase() ?? "onbekend"}` : "plannerbudget niet geladen"}</small></div>
        <div><span>Beschikbaar voor planning</span><strong>{formatGpuBytes(snapshot.budget?.schedulable_free_vram_bytes)}</strong><small>inclusief veiligheidsbeleid</small></div>
      </section>
      {snapshot.budget ? <CapacityBreakdown budget={snapshot.budget} /> : null}

      {!snapshot.budget && budgetsLoaded ? <div className="gpu-observability-note"><AlertTriangle size={16} /><span>Er is geen schedulerbudget voor deze accelerator. ModelForge doet hier geen planningsclaim.</span></div> : null}
      {!budgetsLoaded ? <div className="gpu-observability-note"><AlertTriangle size={16} /><span>Schedulerbudgets zijn niet geladen; alleen direct ontvangen node-telemetrie wordt getoond.</span></div> : null}

      <section className="gpu-residency-list-section">
        <div className="simple-section-heading"><div><span className="eyebrow">GELADEN MODELLEN</span><h3>{!deploymentsLoaded ? "Runtimegegevens niet beschikbaar" : loaded.length ? `${loaded.length} runtime${loaded.length === 1 ? "" : "s"} geladen` : "Geen geladen runtime gemeld"}</h3><p>Alleen residencies met status warm, busy of idle gelden hier als geladen.</p></div></div>
        {loaded.length ? <ol className="gpu-residency-list">{loaded.map((deployment) => <ResidencyRow key={deployment.id} deployment={deployment} projects={projects} onNavigate={onNavigate} />)}</ol> : deploymentsLoaded ? <p className="gpu-empty">ModelForge meldt geen geladen runtime voor deze GPU.</p> : null}
      </section>

      {transitional.length ? <section className="gpu-transition-list"><span className="eyebrow">OVERGANGEN</span><p>{transitional.map((deployment) => `${capabilityLabel(deployment.capability)} (${residencyLabel(deployment.residency?.state ?? "unknown")})${deployment.resource_envelope?.required_vram_bytes ? ` · vereist ${formatGpuBytes(deployment.resource_envelope.required_vram_bytes)}` : ""}`).join(" · ")}</p></section> : null}
      {snapshot.budget?.observed_at ? <footer>Scheduler snapshot: {new Date(snapshot.budget.observed_at).toLocaleString()} · policy <code>{snapshot.budget.policy_revision}</code></footer> : null}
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
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const selected = snapshots.find((snapshot) => snapshot.accelerator.id === selectedId) ?? null;
  const primary = snapshots[0] ?? null;
  const loadedCount = (primary?.deployments ?? []).filter((deployment) => loadedStates.has((deployment.residency?.state ?? "").toLowerCase())).length;

  if (!primary) return <section className="gpu-card-unavailable" aria-label="GPU-capaciteit"><Cpu size={18} /><div><strong>GPU-status niet beschikbaar</strong><small>Er is nog geen acceleratorinventaris ontvangen.</small></div></section>;
  const budget = primary.budget;
  const closeDrawer = () => {
    triggerRef.current?.focus();
    setSelectedId(null);
  };
  return <>
    <button ref={triggerRef} className="gpu-observability-card" onClick={() => setSelectedId(primary.accelerator.id)} aria-haspopup="dialog">
      <span className="gpu-card-icon"><Gauge size={18} /></span>
      <span><small>GPU-CAPACITEIT</small><strong>{primary.accelerator.name}</strong><em>{deploymentsLoaded ? `${loadedCount} geladen runtime${loadedCount === 1 ? "" : "s"}` : "Runtimegegevens niet beschikbaar"} · {formatGpuBytes(budget?.observed_used_vram_bytes ?? primary.accelerator.telemetry?.used_vram_bytes.value)} gebruikt</em></span>
      <span className={`status-pill ${budget?.pressure ? "attention" : "healthy"}`}>{budget?.pressure_state ?? primary.accelerator.status}</span>
    </button>
    {selected ? <GpuDrawer snapshot={selected} projects={projects} deploymentsLoaded={deploymentsLoaded} budgetsLoaded={budgetsLoaded} onNavigate={onNavigate} onClose={closeDrawer} /> : null}
  </>;
}
