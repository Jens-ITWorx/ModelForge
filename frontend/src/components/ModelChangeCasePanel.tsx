import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle, ArrowRight, Check, CheckCircle2, Circle, Copy, HardDrive,
  RotateCcw, ShieldCheck, Sparkles, TestTube2, XCircle,
} from "lucide-react";

import { api, operatorSessionVersion } from "../lib/api";
import {
  capabilityLabel, gateLabel, hardwareFitLabel, modelChangeStatusLabel, shortIdentity,
} from "../lib/user-language";
import type { ModelChangeCase, ProjectRequirementView, ProjectWorkspaceView } from "../model-management-types";
import type { RouteKey } from "../navigation";
import { SelectedModelComparisonsPanel } from "./SelectedModelComparisonsPanel";
import { formatDecimal, formatDateTime } from "../lib/format";

type Role = "viewer" | "operator" | "admin";
type Navigate = (route: RouteKey, path?: string) => void;

const closed = new Set(["checked", "rolled_back", "rejected"]);
const formatBytes = (value: number | null) => value == null ? "Nog niet berekend" : value < 1024 ** 3 ? `${formatDecimal(value / 1024 ** 2, 0)} MiB` : `${formatDecimal(value / 1024 ** 3, 2)} GiB`;
const humanError = (value: unknown) => value instanceof Error ? value.message : "Deze stap kon niet worden uitgevoerd.";

function Progress({ change }: { change: ModelChangeCase }) {
  return <ol className="change-progress" aria-label="Voortgang modelwijziging">
    {change.progress.map((step) => <li key={step.key} className={step.state} aria-current={step.state === "current" ? "step" : undefined}>
      <span className="change-progress-icon" aria-hidden="true">{step.state === "done" ? <Check size={14} /> : step.state === "blocked" ? <AlertTriangle size={14} /> : <Circle size={11} />}</span>
      <span>{step.label}</span>
    </li>)}
  </ol>;
}

function Identity({ title, identity, current = false }: { title: string; identity: ModelChangeCase["current"] | null; current?: boolean }) {
  return <div className={`change-model-side ${current ? "current" : "candidate"}`}>
    <span className="eyebrow">{title}</span>
    <strong>{identity?.display_name ?? (current ? "Actief model niet volledig herleidbaar" : "Nog geen kandidaat gekozen")}</strong>
    <small>{identity?.resolved_commit_sha ? `Versie ${shortIdentity(identity.resolved_commit_sha)}` : current ? "Controleer de technische modelgegevens" : "Zoek een geschikt model vanuit deze wijziging"}</small>
  </div>;
}

function Impact({ change }: { change: ModelChangeCase }) {
  const impact = change.impact;
  return <section className="change-impact" aria-label="Impact van de modelwissel">
    <div className="simple-section-heading"><div><span className="eyebrow">Voor je wisselt</span><h3>Wat wordt geraakt?</h3></div></div>
    <div className="impact-grid">
      <div><strong>{impact.affected_project_count}</strong><span>{impact.affected_project_count === 1 ? "getroffen project" : "getroffen projecten"}</span></div>
      <div><strong>{impact.migration_required ? "Ja" : "Nee"}</strong><span>herindexering / migratie</span></div>
      <div><strong>{impact.application_change_required ? "Ja" : "Nee"}</strong><span>applicatiewijziging</span></div>
      <div><strong>{impact.downtime_expected ? "Mogelijk" : "Niet verwacht"}</strong><span>onderbreking</span></div>
      <div><strong>{impact.rollback_available ? "Beschikbaar" : "Nog niet"}</strong><span>rollback</span></div>
    </div>
    {impact.affected_projects.length ? <p>Betrokken: {impact.affected_projects.join(", ")}.</p> : null}
    {impact.blockers.length ? <div className="change-blockers" role="status"><AlertTriangle size={17} /><div><strong>Nog niet veilig om te activeren</strong><ul>{impact.blockers.map((item) => <li key={item}>{item}</li>)}</ul></div></div> : null}
  </section>;
}

export function ModelChangeCasePanel({
  project, requirement, role, requestedChangeId, onNavigate,
}: {
  project: ProjectWorkspaceView;
  requirement: ProjectRequirementView;
  role: Role;
  requestedChangeId?: string | null;
  onNavigate: Navigate;
}) {
  const [change, setChange] = useState<ModelChangeCase | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  const epoch = useRef(operatorSessionVersion());
  const canWrite = role !== "viewer" && project.active && !requirement.deprecated;
  const canClose = change && !["active", "checked", "rolled_back", "rejected"].includes(change.status);

  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const next = requestedChangeId
        ? await api.modelChange(requestedChangeId)
        : (await api.openModelChangeForBinding(project.key, requirement.id)).items[0] ?? null;
      if (!alive.current || epoch.current !== operatorSessionVersion()) return;
      if (next && next.project_binding_id !== requirement.id) {
        setChange(null);
        if (requestedChangeId && next.project_key !== project.key) {
          window.location.hash = `#/projects/${encodeURIComponent(next.project_key)}?change=${encodeURIComponent(next.id)}`;
        }
        return;
      }
      setChange(next);
    } catch (cause) {
      if (alive.current) setError(humanError(cause));
    } finally { if (alive.current) setLoading(false); }
  }, [project.key, requirement.id, requestedChangeId]);

  useEffect(() => { alive.current = true; void load(); return () => { alive.current = false; }; }, [load]);

  useEffect(() => {
    if (!change?.candidate?.deployment_id || change.selected_comparison_id || !canWrite) return;
    let cancelled = false;
    void api.selectedComparisons(requirement.id).then(async (page) => {
      if (cancelled || !alive.current) return;
      const exact = page.items.find((item) => item.status === "completed" && item.current_deployment_id === change.current.deployment_id && item.candidate_deployment_id === change.candidate?.deployment_id);
      if (!exact) return;
      const linked = await api.linkModelChangeEvidence(change.id, { expected_version: change.version, selected_comparison_id: exact.id });
      if (!cancelled && alive.current) setChange(linked);
    }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [change, canWrite, requirement.id]);

  const taskName = capabilityLabel(requirement.capability);
  const primary = useMemo(() => {
    if (!change) return null;
    if (["searching", "found", "source_checked"].includes(change.status)) return { label: change.next_action, route: "discover" as RouteKey, path: `#/updates?change=${change.id}&project=${encodeURIComponent(project.key)}&task=${encodeURIComponent(requirement.capability)}` };
    if (change.status === "downloaded") return { label: "Kandidaat klaarzetten om te testen", route: "lab" as RouteKey, path: `#/advanced/lab?change=${change.id}` };
    if (change.status === "ready_to_test") return { label: "Test kandidaat", route: "lab" as RouteKey, path: `#/advanced/lab?change=${change.id}` };
    if (change.status === "tested") return { label: "Vergelijk met huidig model", route: "evaluation" as RouteKey, path: `#/advanced/evaluation?change=${change.id}` };
    if (change.status === "comparison_available") return { label: "Voorbereiden om te wisselen", route: "lifecycle" as RouteKey, path: `#/advanced/lifecycle?change=${change.id}` };
    if (change.status === "migration_required") return { label: "Herindexering voorbereiden", route: "migrations" as RouteKey, path: `#/advanced/migrations?change=${change.id}` };
    if (change.status === "ready_to_activate") return { label: "Veilig activeren", route: "lifecycle" as RouteKey, path: `#/advanced/lifecycle?change=${change.id}` };
    return null;
  }, [change, project.key, requirement.capability]);

  async function start() {
    if (!canWrite || busy) return;
    setBusy(true); setError(null);
    try {
      const created = await api.createModelChange(requirement.id, `${taskName} verbeteren voor ${project.name}`);
      if (alive.current) { setChange(created); window.location.hash = `#/changes/${created.id}`; }
    } catch (cause) { if (alive.current) setError(humanError(cause)); }
    finally { if (alive.current) setBusy(false); }
  }

  async function refresh() {
    if (!change || busy) return;
    setBusy(true); setError(null);
    try { const next = await api.refreshModelChange(change.id, change.version); if (alive.current) setChange(next); }
    catch (cause) { if (alive.current) { setError(humanError(cause)); await load(); } }
    finally { if (alive.current) setBusy(false); }
  }

  async function reject() {
    if (!change || !canClose || busy) return;
    setBusy(true); setError(null);
    try { const next = await api.rejectModelChange(change.id, change.version, "Kandidaat vanuit project afgewezen"); if (alive.current) setChange(next); }
    catch (cause) { if (alive.current) setError(humanError(cause)); }
    finally { if (alive.current) setBusy(false); }
  }

  if (loading) return <div className="change-case-loading" role="status">Modelwijzigingen laden…</div>;
  if (!change) return <section className="change-case-empty">
    <div><Sparkles size={18} /><div><strong>Een beter model proberen?</strong><p>Start één begeleide wijziging voor {taskName}. Het huidige model blijft actief tot alle vereiste controles en goedkeuringen klaar zijn.</p></div></div>
    {error ? <p role="alert">{error}</p> : null}
    {canWrite ? <button className="standalone-action" onClick={() => void start()} disabled={busy}>{busy ? "Starten…" : "Model vervangen"}<ArrowRight size={15} /></button> : <small>Alleen een operator kan een modelwijziging starten.</small>}
  </section>;

  return <section className="model-change-case" aria-label={`Modelwijziging voor ${taskName}`}>
    <header className="change-case-header">
      <div><span className="eyebrow">Modelwijziging</span><h3>{taskName}</h3><p>Alles voor deze wissel blijft gekoppeld aan {project.name}; een kandidaat kan geen ander project ongemerkt wijzigen.</p></div>
      <span className={`status-pill change-${change.status}`}>{closed.has(change.status) ? <CheckCircle2 size={14} /> : <Sparkles size={14} />}{modelChangeStatusLabel(change.status)}</span>
    </header>
    <Progress change={change} />
    {error ? <div className="error-banner" role="alert"><strong>Deze stap kon niet worden uitgevoerd</strong><span>{error}</span><button onClick={() => void load()}>Vernieuwen</button></div> : null}
    <div className="change-model-comparison"><Identity title="HUIDIG MODEL" identity={change.current} current /><ArrowRight size={20} aria-hidden="true" /><Identity title="KANDIDAAT" identity={change.candidate} /></div>

    {change.candidate ? <div className="candidate-readiness">
      <div><ShieldCheck size={16} /><span>Bron/licentie</span><strong>{gateLabel(change.acquisition.license_gate)}</strong></div>
      <div><ShieldCheck size={16} /><span>Security</span><strong>{gateLabel(change.acquisition.security_gate)}</strong></div>
      <div><TestTube2 size={16} /><span>Hardware</span><strong>{hardwareFitLabel(change.acquisition.hardware_fit)}</strong></div>
      <div><HardDrive size={16} /><span>Lokale opslag</span><strong>{formatBytes(change.acquisition.storage_bytes)}</strong></div>
    </div> : null}

    {change.status === "tested" || change.status === "ready_to_test" ? <details className="secondary-workflow"><summary>Test en vergelijking voor deze projecttaak</summary><p>Gebruik representatieve projectdata. De kandidaat blijft niet-productie; vergelijking alleen vormt nooit een promotie.</p><SelectedModelComparisonsPanel project={project} role={role} /></details> : null}

    {!["searching", "found", "source_checked", "downloaded"].includes(change.status) ? <Impact change={change} /> : null}

    <div className="change-case-actions">
      {primary ? <button className="primary-action" onClick={() => { if (primary.path) window.location.hash = primary.path.slice(1); onNavigate(primary.route, primary.path); }}>{primary.label}<ArrowRight size={15} /></button> : null}
      {change.status === "active" ? <button className="primary-action" onClick={() => void refresh()} disabled={busy}>{busy ? "Controleren…" : "Gezondheid controleren"}<CheckCircle2 size={15} /></button> : null}
      {change.status === "checked" && change.impact.rollback_available ? <button className="standalone-action" onClick={() => onNavigate("lifecycle", `#/advanced/lifecycle?change=${change.id}`)}><RotateCcw size={15} />Terugrollen</button> : null}
      {!closed.has(change.status) && change.status !== "active" ? <button className="quiet-action" onClick={() => void refresh()} disabled={busy}>Status vernieuwen</button> : null}
      {canClose ? <button className="quiet-action danger-text" onClick={() => void reject()} disabled={busy}><XCircle size={14} />Kandidaat afwijzen</button> : null}
    </div>

    <details className="technical-details"><summary>Technische details</summary>
      <div className="technical-id-grid">
        <span>Wijzigingsdossier <code>{change.id}</code></span>
        <span>Projectkoppeling <code>{change.project_binding_id}</code></span>
        <span>Huidige uitrol <code>{change.current.deployment_id}</code></span>
        {change.candidate?.deployment_id ? <span>Kandidaatuitrol <code>{change.candidate.deployment_id}</code></span> : null}
        {change.selected_comparison_id ? <span>Vergelijking <code>{change.selected_comparison_id}</code></span> : null}
        <button className="copy-technical" onClick={() => void navigator.clipboard.writeText(change.id)}><Copy size={13} />Dossier-ID kopiëren</button>
      </div>
      <p>Laatst gewijzigd door {change.updated_by} · {formatDateTime(change.updated_at)}.</p>
    </details>
  </section>;
}
