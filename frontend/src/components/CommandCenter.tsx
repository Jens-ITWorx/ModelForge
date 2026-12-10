import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle, ArrowRight, Boxes, CheckCircle2, Clock3, FolderKanban, GitPullRequest, Plus, RefreshCw, Search,
  Sparkles, Wrench,
} from "lucide-react";

import { useVisiblePolling } from "../lib/useVisiblePolling";
import { api } from "../lib/api";
import { projectHealth } from "../lib/model-management";
import { blockerLabel, capabilityLabel, environmentLabel, modelChangeStatusLabel, projectHealthLabel } from "../lib/user-language";
import type { ModelChangeCase, ProjectWorkspaceView } from "../model-management-types";
import { navigation } from "../navigation";
import type {
  CapabilityDeployment, HardwareState, ModelSummary, ModelUpdateNotice, ProjectIntegration,
  ProjectSummary, SchedulerBudget, SystemMetadata,
} from "../types";
import { ProjectOnboardingWizard } from "./ProjectOnboardingWizard";
import { GpuResidencyCard } from "./GpuResidencyDrawer";

type Props = {
  canCreateProject: boolean;
  modelTotal: number | null;
  system: SystemMetadata | null;
  models: ModelSummary[];
  projects: ProjectSummary[];
  integrations: ProjectIntegration[];
  hardware: HardwareState | null;
  deployments: CapabilityDeployment[];
  budgets: SchedulerBudget[];
  deploymentsLoaded: boolean;
  budgetsLoaded: boolean;
  pollError: string | null;
  lastUpdated: Date | null;
  refreshing: boolean;
  onRefresh: () => void | Promise<void>;
  onNavigate: (key: string, path?: string) => void;
};

type ActivityItem = { id: string; at: string; text: string; projectKey: string };

export function CommandCenter(props: Props) {
  const [workspaceProjects, setWorkspaceProjects] = useState<ProjectWorkspaceView[]>([]);
  const [notices, setNotices] = useState<ModelUpdateNotice[]>([]);
  const [changes, setChanges] = useState<ModelChangeCase[]>([]);
  const [query, setQuery] = useState("");
  const [wizardOpen, setWizardOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshIndex, setRefreshIndex] = useState(0);
  const reloadSummary = useRef<() => void>(() => {});
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    let pending = false;
    async function loadSummary() {
      if (pending) return;
      pending = true;
      try {
        const [projects, updates, changes] = await Promise.all([api.projectWorkspace(), api.modelUpdateNotices(), api.modelChanges()]);
        if (!alive) return;
        setWorkspaceProjects(projects);
        setNotices(updates);
        setChanges(changes.items);
        setError(null);
      } catch (cause) {
        if (alive) setError(cause instanceof Error ? cause.message : "Het overzicht kon niet volledig worden geladen.");
      } finally {
        pending = false;
        if (alive) setLoading(false);
      }
    }
    reloadSummary.current = loadSummary;
    setLoading(true);
    void loadSummary();
    return () => { alive = false; };
  }, [refreshIndex]);
  useVisiblePolling(() => reloadSummary.current(), 60_000);

  function refresh() {
    setRefreshIndex((index) => index + 1);
    void props.onRefresh();
  }

  const summaryReady = !loading && !error;

  const newUpdates = notices.filter((notice) => notice.status === "new");
  const openChanges = changes.filter((change) => !change.closed_at && !["checked", "rolled_back", "rejected"].includes(change.status));
  const projectStates = workspaceProjects.map((project) => ({ project, health: projectHealth(project) }));
  const healthyProjects = projectStates.filter((item) => item.health === "healthy").length;
  const attentionProjects = projectStates.filter((item) => item.health !== "healthy");

  const issues = useMemo(() => {
    const seen = new Set<string>();
    return workspaceProjects.flatMap((project) => project.requirements.flatMap((requirement) => requirement.blockers.map((message) => ({ project, requirement, message })))).filter((item) => {
      const key = `${item.project.id}:${item.requirement.capability}:${blockerLabel(item.message)}`;
      if (seen.has(key)) return false; seen.add(key); return true;
    }).slice(0, 8);
  }, [workspaceProjects]);

  const activity = useMemo<ActivityItem[]>(() => {
    const clientActivity = workspaceProjects.flatMap((project) => project.clients.filter((client) => client.last_used_at).map((client) => ({ id: `client-${client.id}-${client.last_used_at}`, at: client.last_used_at as string, projectKey: project.key, text: `${project.name} gebruikte ${client.allowed_capabilities.map(capabilityLabel).join(", ")}` })));
    const changeActivity = changes.map((change) => ({ id: `change-${change.id}-${change.updated_at}`, at: change.updated_at, projectKey: change.project_key, text: `${change.project_name}: ${capabilityLabel(change.capability)} — ${modelChangeStatusLabel(change.status)}` }));
    return [...clientActivity, ...changeActivity].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).slice(0, 10);
  }, [workspaceProjects, changes]);

  const search = query.trim().toLowerCase();
  const projectResults = search ? workspaceProjects.filter((project) => [project.name, project.key, project.description, project.owner ?? "", ...project.requirements.map((item) => capabilityLabel(item.capability)), ...project.requirements.map((item) => item.serving_model?.display_name ?? "")].some((value) => value.toLowerCase().includes(search))).slice(0, 6) : [];
  const modelResults = search ? props.models.filter((model) => [model.display_name, model.key, model.upstream_source].some((value) => value.toLowerCase().includes(search))).slice(0, 6) : [];
  const changeResults = search ? changes.filter((change) => [change.project_name, capabilityLabel(change.capability), change.current.display_name ?? "", change.candidate?.display_name ?? "", modelChangeStatusLabel(change.status)].some((value) => value.toLowerCase().includes(search))).slice(0, 6) : [];
  const screenResults = search ? navigation.filter((item) => [item.label, item.shortDescription, item.description, ...item.keywords].some((value) => value.toLowerCase().includes(search))).slice(0, 6) : [];
  const hasSearchResults = projectResults.length + modelResults.length + changeResults.length + screenResults.length > 0;

  function openHash(hash: string) { window.location.hash = hash.startsWith("#") ? hash.slice(1) : hash; setQuery(""); }

  return <>
    <div className="user-dashboard">
      <section className="dashboard-search-section" aria-label="Alles zoeken">
        <div className="dashboard-top-actions"><div className="global-search-box"><Search size={18} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Zoek project, model, wijziging of functie…" aria-label="ModelForge doorzoeken" />{query ? <button className="quiet-action" onClick={() => setQuery("")}>Wissen</button> : null}</div>{props.canCreateProject ? <button className="primary-action" onClick={() => setWizardOpen(true)}><Plus size={15} />Nieuw project</button> : null}</div>
        {search ? <div className="global-search-results" role="region" aria-label="Zoekresultaten">
          {!hasSearchResults ? <div className="simple-empty"><Search size={18} /><div><strong>Geen resultaten</strong><p>Probeer een projectnaam, model, AI-taak of functie.</p></div></div> : null}
          {projectResults.length ? <SearchGroup title="Projecten">{projectResults.map((project) => <button key={project.id} onClick={() => openHash(`#/projects/${encodeURIComponent(project.key)}`)}><FolderKanban size={15} /><span><strong>{project.name}</strong><small>{environmentLabel(project.environment)} · {project.requirements.length} {project.requirements.length === 1 ? "AI-taak" : "AI-taken"}</small></span><ArrowRight size={14} /></button>)}</SearchGroup> : null}
          {modelResults.length ? <SearchGroup title="Modellen">{modelResults.map((model) => <button key={model.id} onClick={() => openHash(`#/models/${model.id}`)}><Sparkles size={15} /><span><strong>{model.display_name}</strong><small>{model.upstream_source}</small></span><ArrowRight size={14} /></button>)}</SearchGroup> : null}
          {changeResults.length ? <SearchGroup title="Openstaande wijzigingen">{changeResults.map((change) => <button key={change.id} onClick={() => openHash(`#/changes/${change.id}`)}><Wrench size={15} /><span><strong>{change.project_name} · {capabilityLabel(change.capability)}</strong><small>{modelChangeStatusLabel(change.status)}</small></span><ArrowRight size={14} /></button>)}</SearchGroup> : null}
          {screenResults.length ? <SearchGroup title="Functies">{screenResults.map((item) => <button key={item.key} onClick={() => { props.onNavigate(item.key); setQuery(""); }}><item.icon size={15} /><span><strong>{item.label}</strong><small>{item.shortDescription}</small></span><ArrowRight size={14} /></button>)}</SearchGroup> : null}
        </div> : null}
      </section>

      {summaryReady && props.canCreateProject && !workspaceProjects.length ? <section className="first-project-callout"><Sparkles size={22} /><div><h2>Maak je eerste project</h2><p>ModelForge begeleidt je van AI-taak en actief model tot applicatietoegang en verbindingstest.</p></div><button className="primary-action" onClick={() => setWizardOpen(true)}>Eerste project instellen <ArrowRight size={15} /></button></section> : null}

      <section className="dashboard-kpis" aria-label="Samenvatting">
        <Metric label="Projecten" icon={FolderKanban} value={summaryReady ? workspaceProjects.length : null} detail={`${healthyProjects} zonder actie`} onClick={() => props.onNavigate("projects")} />
        <Metric label="Modellen" icon={Boxes} value={props.modelTotal} detail="in het register" onClick={() => props.onNavigate("models")} />
        <Metric label="Updates" icon={RefreshCw} value={summaryReady ? newUpdates.length : null} detail={notices.length === 100 ? "in de laatste 100 meldingen" : "nieuw te bekijken"} onClick={() => props.onNavigate("discover")} />
        <Metric label="Openstaande wijzigingen" icon={GitPullRequest} value={summaryReady ? openChanges.length : null} detail="in behandeling" onClick={() => { if (openChanges[0]) openHash(`#/changes/${openChanges[0].id}`); else props.onNavigate("projects"); }} />
      </section>

      <GpuResidencyCard hardware={props.hardware} deployments={props.deployments} deploymentsLoaded={props.deploymentsLoaded} budgets={props.budgets} budgetsLoaded={props.budgetsLoaded} projects={workspaceProjects} onNavigate={props.onNavigate} />

      {error ? <div className="error-banner" role="alert"><strong>Projectstatus niet beschikbaar</strong><span>{error}</span><button onClick={refresh}>Opnieuw proberen</button></div> : null}
      {loading ? <p role="status">Projectstatus laden…</p> : null}

      {summaryReady ? <div className="dashboard-worklist">
      <section className="dashboard-attention">
        <div className="simple-section-heading"><div><h2>Aandachtspunten</h2></div></div>
        {!issues.length && !attentionProjects.length && !newUpdates.length && !openChanges.length ? <div className="no-action-needed"><CheckCircle2 size={20} /><div><strong>Geen openstaande acties</strong><p>Er zijn geen acties in het geladen overzicht.</p></div></div> : <div className="dashboard-action-list">
          {issues.map(({ project, requirement, message }) => <button key={`${project.id}:${requirement.id}:${message}`} onClick={() => openHash(`#/projects/${encodeURIComponent(project.key)}`)}><AlertTriangle size={17} /><span><strong>{project.name} · {capabilityLabel(requirement.capability)}</strong><small>{blockerLabel(message)}</small></span><ArrowRight size={15} /></button>)}
          {attentionProjects.filter(({ project }) => !issues.some((issue) => issue.project.id === project.id)).slice(0, 4).map(({ project, health }) => <button key={project.id} onClick={() => openHash(`#/projects/${encodeURIComponent(project.key)}`)}><AlertTriangle size={17} /><span><strong>{project.name}</strong><small>{projectHealthLabel(health)}</small></span><ArrowRight size={15} /></button>)}
          {newUpdates.slice(0, 4).map((notice) => <button key={notice.id} onClick={() => props.onNavigate("discover")}><Sparkles size={17} /><span><strong>Nieuwe modelupdate beschikbaar</strong><small>{props.models.find((model) => model.id === notice.model_id)?.display_name ?? "Model"} · nog niet getest of actief</small></span><ArrowRight size={15} /></button>)}
          {openChanges.slice(0, 4).map((change) => <button key={change.id} onClick={() => openHash(`#/changes/${change.id}`)}><Clock3 size={17} /><span><strong>{change.project_name} · {capabilityLabel(change.capability)}</strong><small>{change.next_action}</small></span><ArrowRight size={15} /></button>)}
        </div>}
      </section>

      <section className="dashboard-projects">
        <div className="simple-section-heading"><div><h2>Projectstatus</h2></div><button className="quiet-action" onClick={() => props.onNavigate("projects")}>Alle projecten <ArrowRight size={14} /></button></div>
        {workspaceProjects.length === 0 ? <p>Er zijn nog geen projecten geregistreerd.</p> : null}
        <div className="dashboard-project-grid">{projectStates.slice(0, 8).map(({ project, health }) => <button key={project.id} onClick={() => openHash(`#/projects/${encodeURIComponent(project.key)}`)}><div><strong>{project.name}</strong><small>{environmentLabel(project.environment)} · {project.requirements.length} {project.requirements.length === 1 ? "AI-taak" : "AI-taken"}</small></div><span className={`status-pill health-${health}`}>{health === "healthy" ? <CheckCircle2 size={13} /> : <AlertTriangle size={13} />}{projectHealthLabel(health)}</span><p>{project.requirements.map((requirement) => requirement.serving_model?.display_name ?? capabilityLabel(requirement.capability)).slice(0, 3).join(" · ")}</p></button>)}</div>
      </section>

      </div> : null}
      {summaryReady ? <section className="dashboard-activity"><div className="simple-section-heading"><div><h2>Recente activiteit</h2></div><button className="secondary-action" disabled={props.refreshing} onClick={refresh}>{props.refreshing ? "Vernieuwen…" : "Vernieuwen"}</button></div>{activity.length ? <ol>{activity.map((item) => <li key={item.id}><button onClick={() => openHash(`#/projects/${encodeURIComponent(item.projectKey)}`)}><Clock3 size={14} /><span><strong>{item.text}</strong><time>{new Date(item.at).toLocaleString()}</time></span></button></li>)}</ol> : <p>Nog geen recente projectactiviteit.</p>}</section> : null}

      <details className="technical-details dashboard-platform-details"><summary>Platformstatus</summary><div className="simple-tech-grid"><div><dt>ModelForge</dt><dd>{props.system?.version ?? "onbekend"}</dd></div><div><dt>Compute-nodes</dt><dd>{props.hardware?.overview.node_count ?? "niet geladen"}</dd></div><div><dt>Deployments</dt><dd>{props.deploymentsLoaded ? props.deployments.length : "niet geladen"}</dd></div><div><dt>Schedulerbudgets</dt><dd>{props.budgetsLoaded ? props.budgets.length : "niet geladen"}</dd></div><div><dt>Integraties</dt><dd>{props.integrations.length}</dd></div><div><dt>Hardware bijgewerkt</dt><dd>{props.lastUpdated?.toLocaleString() ?? "nog niet"}</dd></div></div>{props.pollError ? <p>{props.pollError}</p> : null}</details>
    </div>
    {wizardOpen ? <ProjectOnboardingWizard onClose={() => setWizardOpen(false)} onCompleted={(project) => { setWizardOpen(false); window.location.hash = `#/projects/${encodeURIComponent(project.key)}`; }} /> : null}
  </>;
}

function Metric({ label, value, detail, icon: Icon, onClick }: {
  label: string; value: number | null; detail: string; icon: typeof Boxes; onClick: () => void;
}) {
  return <button onClick={onClick}>
    <span className="metric-label"><Icon size={16} aria-hidden="true" />{label}</span>
    <strong>{value ?? "—"}</strong><small>{value === null ? "Nog niet bevestigd" : detail}</small>
  </button>;
}

function SearchGroup({ title, children }: { title: string; children: ReactNode }) {
  return <section className="global-search-group"><h3>{title}</h3><div>{children}</div></section>;
}
