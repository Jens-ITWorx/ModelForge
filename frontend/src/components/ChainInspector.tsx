import { useEffect, useRef, type ReactNode } from "react";
import { ArrowRight, X } from "lucide-react";

import { latest, routeHealthLabel, type ChainModel, type ChainNode } from "../lib/chain";
import { formatDateTime, formatGiB, formatNumber, formatRelative } from "../lib/format";
import { gpuEvidence } from "../lib/gpu-evidence";
import { projectHealth } from "../lib/model-management";
import { blockerLabel, capabilityLabel, capabilityPurpose, environmentLabel, modelChangeStatusLabel, projectHealthLabel, stateLabel } from "../lib/user-language";
import { GpuCapacityEvidence } from "./GpuCapacityEvidence";
import { nodeTitle, toneLabel } from "./ChainMap";

const kindLabel = { project: "Project", task: "AI-taak", route: "Route", model: "Model", gpu: "GPU" } as const;

function Facts({ items }: { items: Array<[string, ReactNode]> }) {
  return <dl className="inspector-facts">{items.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>;
}

function Mono({ value }: { value: string | null | undefined }) {
  return value ? <code title={value}>{value.length > 16 ? `${value.slice(0, 16)}…` : value}</code> : <>niet gemeld</>;
}

export function ChainInspector({ node, model, now, leaving = false, onSelect, onNavigate, onClose }: {
  node: ChainNode;
  leaving?: boolean;
  model: ChainModel;
  now: number;
  onSelect: (id: string) => void;
  onNavigate: (key: string, path?: string) => void;
  onClose: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  // Focus follows the inspector only when it is fully in view; a stacked inspector below the map
  // keeps focus on the node, so selecting never scrolls the map away.
  useEffect(() => {
    const element = heading.current;
    if (!element) return;
    const box = element.closest("aside")?.getBoundingClientRect();
    if (box && box.top >= 0 && box.bottom <= window.innerHeight) element.focus({ preventScroll: true });
  }, [node.id]);
  const lanes = model.lanes.filter((lane) => node.laneIds.includes(lane.id));
  const lastUse = latest(lanes.map((lane) => lane.lastUsedAt));

  let body: ReactNode = null;
  let action: ReactNode = null;
  const ref = node.ref;

  if (ref.kind === "project") {
    const project = ref.project;
    body = <>
      <Facts items={[
        ["Status", projectHealthLabel(projectHealth(project))],
        ["Omgeving", environmentLabel(project.environment)],
        ["Eigenaar", project.owner ?? "niet ingesteld"],
        ["Applicaties", formatNumber(project.clients.length)],
        ["Laatst gebruikt", lastUse ? formatRelative(lastUse, now) : "geen gebruik gemeld"],
      ]} />
      <h3 className="inspector-sub">AI-taken · {project.requirements.length}</h3>
      {project.requirements.length ? <ul className="inspector-links">{project.requirements.map((requirement) => {
        const id = `task:${project.id}:${requirement.id}`;
        const taskNode = model.nodes.get(id);
        return <li key={requirement.id}><button type="button" onClick={() => onSelect(id)}><span className={`tone-dot tone-${taskNode?.tone ?? "unknown"}`} aria-hidden="true" /><span>{capabilityLabel(requirement.capability)}<span className="visually-hidden">, {toneLabel[taskNode?.tone ?? "unknown"]}</span></span><small>{requirement.serving_model?.display_name ?? "geen model"}</small></button></li>;
      })}</ul> : <p className="inspector-note">Dit project heeft nog geen AI-taken.</p>}
    </>;
    action = <button type="button" className="primary-action" onClick={() => onNavigate("projects", `#/projects/${encodeURIComponent(project.key)}`)}>Project openen <ArrowRight size={14} /></button>;
  }

  if (ref.kind === "task") {
    const { project, requirement } = ref;
    const lane = lanes[0];
    body = <>
      <p className="inspector-lead">{capabilityPurpose(requirement.capability)}</p>
      <Facts items={[
        ["Project", project.name],
        ["Toestand", stateLabel(requirement.state)],
        ["Model", requirement.serving_model?.display_name ?? "geen actief model"],
        ["Toegang", requirement.credential_ready ? "sleutel klaar" : "geen geldige sleutel"],
        ["Verbinding getest", requirement.connectivity_checked_at ? formatDateTime(requirement.connectivity_checked_at) : "nog niet"],
        ["Taak getest", requirement.capability_checked_at ? formatDateTime(requirement.capability_checked_at) : "nog niet"],
        ["Laatst gebruikt", lane?.lastUsedAt ? formatRelative(lane.lastUsedAt, now) : "geen gebruik gemeld"],
      ]} />
      {requirement.blockers.length ? <><h3 className="inspector-sub signal">Blokkades · {requirement.blockers.length}</h3><ul className="inspector-list">{requirement.blockers.map((blocker) => <li key={blocker}>{blockerLabel(blocker)}</li>)}</ul></> : null}
      {lane?.gap ? <p className="inspector-note signal">De keten stopt hier: {lane.gap === "route" ? "er is geen route aan deze AI-taak gekoppeld" : lane.gap === "model" ? "de route meldt geen actief model" : "de route meldt geen GPU"}.</p> : null}
      {lane?.unresolved ? <p className="inspector-note">De route van deze taak is niet geladen, dus de GPU is nu niet bekend. Dat is geen fout in de keten.</p> : null}
      {lane?.changes.length ? <><h3 className="inspector-sub">Lopende wijziging{lane.changes.length > 1 ? `en · ${lane.changes.length}` : ""}</h3>{lane.changes.map((change) => <button key={change.id} type="button" className="inspector-change" onClick={() => onNavigate("projects", `#/changes/${change.id}`)}><span>{modelChangeStatusLabel(change.status)}</span><small>{change.next_action}</small><ArrowRight size={14} aria-hidden="true" /></button>)}</> : null}
    </>;
    action = <button type="button" className="primary-action" onClick={() => onNavigate("projects", `#/projects/${encodeURIComponent(project.key)}`)}>Taak beheren <ArrowRight size={14} /></button>;
  }

  if (ref.kind === "route") {
    const deployment = ref.deployment;
    body = deployment ? <>
      <Facts items={[
        ["Gezondheid", routeHealthLabel(deployment.health_status)],
        ["Kanaal", `${deployment.channel}${deployment.production ? " · productie" : ""}`],
        ["Residency", deployment.residency?.state ?? "onbekend"],
        ["Actieve requests", formatNumber(deployment.residency?.active_requests)],
        ["Laatst gebruikt", deployment.residency?.last_used_at ? formatRelative(deployment.residency.last_used_at, now) : "niet gemeld"],
        ["Gelijktijdig max.", formatNumber(deployment.max_concurrency)],
        ["Warm houden", `${formatNumber(deployment.keep_warm_seconds)} s`],
        ["Resident VRAM", formatGiB(deployment.residency?.measured_resident_vram_bytes)],
        ["Config", <Mono key="config" value={deployment.config_fingerprint} />],
      ]} />
      <h3 className="inspector-sub">Gebruikt door · {lanes.length}</h3>
      <ul className="inspector-links">{lanes.map((lane) => <li key={lane.id}><button type="button" onClick={() => onSelect(`task:${lane.id}`)}><span>{capabilityLabel(lane.capability)}</span><small>{model.nodes.get(`project:${lane.projectId}`)?.label}</small></button></li>)}</ul>
    </> : <p className="inspector-note">De routegegevens zijn niet geladen. De koppeling komt uit het project; de live toestand van deze route is nu niet bevestigd.</p>;
    action = <button type="button" className="primary-action" onClick={() => onNavigate("capabilities", `#/advanced/capabilities?deployment=${encodeURIComponent(ref.deploymentId)}`)}>Route inspecteren <ArrowRight size={14} /></button>;
  }

  if (ref.kind === "model") {
    const served = ref.model;
    body = <>
      <Facts items={[
        ["Bron", served.upstream_source],
        ["Revisie", served.upstream_revision],
        ["Commit", <Mono key="sha" value={served.resolved_commit_sha} />],
        ["Artefact", served.artifact_availability === "local" ? "lokaal aanwezig" : served.artifact_availability],
        ["Kanaal", `${served.channel}${served.production ? " · productie" : ""}`],
      ]} />
      <h3 className="inspector-sub">Bedient · {lanes.length}</h3>
      <ul className="inspector-links">{lanes.map((lane) => <li key={lane.id}><button type="button" onClick={() => onSelect(`task:${lane.id}`)}><span>{capabilityLabel(lane.capability)}</span><small>{model.nodes.get(`project:${lane.projectId}`)?.label}</small></button></li>)}</ul>
    </>;
    action = <button type="button" className="primary-action" onClick={() => onNavigate("models", `#/models/${encodeURIComponent(served.model_id)}`)}>Model openen <ArrowRight size={14} /></button>;
  }

  if (ref.kind === "gpu") {
    const snapshot = ref.snapshot;
    const planningVerified = snapshot ? gpuEvidence(snapshot.budget, now, snapshot).plannerFree !== null : false;
    body = snapshot ? <>
      <Facts items={[
        ["Node", snapshot.node.display_name],
        ["Druk", planningVerified && snapshot.budget ? snapshot.budget.pressure_state.toLowerCase() : "planning niet bevestigd"],
        ["Totaal", formatGiB(snapshot.budget?.total_vram_bytes ?? snapshot.accelerator.total_vram_bytes.value)],
        ["Routes", formatNumber(snapshot.deployments.length)],
        ["Gekoppelde taken", formatNumber(lanes.length)],
      ]} />
      <GpuCapacityEvidence budget={snapshot.budget} hardware={snapshot} now={now} />
    </> : <p className="inspector-note">Een route verwijst naar deze GPU, maar de hardware-inventaris kent haar niet.</p>;
    action = snapshot ? <button type="button" className="primary-action" onClick={() => onNavigate("nodes", `#/nodes/${encodeURIComponent(snapshot.node.id)}`)}>Hardware openen <ArrowRight size={14} /></button> : null;
  }

  return <aside className={`chain-inspector${leaving ? " leaving" : ""}`} aria-labelledby="chain-inspector-title" inert={leaving || undefined}>
    <header>
      <div><span className="micro-label">{kindLabel[node.column]} · <span className={`tone-text tone-${node.tone}`}>{toneLabel[node.tone]}</span>{node.live ? " · recent gebruikt" : ""}</span>
        <h2 id="chain-inspector-title" ref={heading} tabIndex={-1}>{nodeTitle(node)}</h2></div>
      <button type="button" className="inspector-close" onClick={onClose} aria-label="Inspector sluiten" title="Sluiten (Esc)"><X size={15} /></button>
    </header>
    <div className="inspector-body">{body}</div>
    {action ? <footer>{action}</footer> : null}
  </aside>;
}
