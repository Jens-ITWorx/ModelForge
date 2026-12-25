import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, AlertTriangle, ArrowRight, CheckCircle2, ChevronRight, Filter,
  KeyRound, Search, Settings2, Sparkles,
} from "lucide-react";

import { api } from "../lib/api";
import { credentialHealth, credentialHealthLabels, projectHealth, requirementAttention } from "../lib/model-management";
import {
  blockerAction, blockerLabel, capabilityLabel, capabilityPurpose, environmentLabel,
  projectHealthLabel, shortIdentity, stateLabel, userErrorMessage,
} from "../lib/user-language";
import type { ProjectHealth, ProjectWorkspaceView } from "../model-management-types";
import type { RouteKey } from "../navigation";
import { ModelChangeCasePanel } from "./ModelChangeCasePanel";
import { ProjectOnboardingWizard } from "./ProjectOnboardingWizard";
import { ProjectsWorkspace } from "./ProjectsWorkspace";
import { formatDate, formatDateTime } from "../lib/format";

type Role = "viewer" | "operator" | "admin";
type Sort = "attention" | "name" | "recent" | "production";
const PROJECT_PREFERENCES_KEY = "modelforge.project-library-preferences";
type ProjectPreferences = { query: string; health: string; environment: string; task: string; attentionOnly: boolean; sort: Sort };

function readProjectPreferences(): ProjectPreferences {
  try {
    const value = JSON.parse(window.localStorage.getItem(PROJECT_PREFERENCES_KEY) ?? "{}") as Partial<ProjectPreferences>;
    return { query: typeof value.query === "string" ? value.query : "", health: typeof value.health === "string" ? value.health : "", environment: typeof value.environment === "string" ? value.environment : "", task: typeof value.task === "string" ? value.task : "", attentionOnly: value.attentionOnly === true, sort: ["attention", "name", "recent", "production"].includes(value.sort ?? "") ? value.sort as Sort : "attention" };
  } catch { return { query: "", health: "", environment: "", task: "", attentionOnly: false, sort: "attention" }; }
}

function statusRank(value: ProjectHealth): number {
  return { blocked: 0, attention: 1, incomplete: 2, unavailable: 3, healthy: 4 }[value];
}

function updatedAt(project: ProjectWorkspaceView): number {
  const clientTimes = project.clients.map((client) => Date.parse(client.last_used_at ?? client.created_at)).filter(Number.isFinite);
  return Math.max(0, ...clientTimes);
}

function projectMatches(project: ProjectWorkspaceView, query: string, health: string, environment: string, task: string, attentionOnly: boolean): boolean {
  const normalized = query.trim().toLowerCase();
  if (normalized && ![project.name, project.key, project.owner ?? "", project.description, ...project.requirements.map((item) => capabilityLabel(item.capability)), ...project.requirements.map((item) => item.serving_model?.display_name ?? "")].some((value) => value.toLowerCase().includes(normalized))) return false;
  if (health && projectHealth(project) !== health) return false;
  if (environment && (project.environment ?? "") !== environment) return false;
  if (task && !project.requirements.some((item) => item.capability === task)) return false;
  if (attentionOnly && projectHealth(project) === "healthy") return false;
  return true;
}

export function ProjectFirstWorkspace({
  role, selectedProjectKey, selectedChangeId, onNavigate,
}: {
  role: Role;
  selectedProjectKey?: string | null;
  selectedChangeId?: string | null;
  onNavigate: (route: RouteKey, path?: string) => void;
}) {
  const [projects, setProjects] = useState<ProjectWorkspaceView[]>([]);
  const [selected, setSelected] = useState(selectedProjectKey ?? "");
  const [query, setQuery] = useState(() => readProjectPreferences().query);
  const [health, setHealth] = useState(() => readProjectPreferences().health);
  const [environment, setEnvironment] = useState(() => readProjectPreferences().environment);
  const [task, setTask] = useState(() => readProjectPreferences().task);
  const [attentionOnly, setAttentionOnly] = useState(() => readProjectPreferences().attentionOnly);
  const [sort, setSort] = useState<Sort>(() => readProjectPreferences().sort);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [wizardOpen, setWizardOpen] = useState(false);

  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const next = await api.projectWorkspace();
      setProjects(next);
      // Without an explicit choice the page opens on the project that needs attention most.
      const mostUrgent = [...next].sort((a, b) => statusRank(projectHealth(a)) - statusRank(projectHealth(b)) || a.name.localeCompare(b.name))[0];
      setSelected((current) => selectedProjectKey && next.some((item) => item.key === selectedProjectKey) ? selectedProjectKey : current && next.some((item) => item.key === current) ? current : mostUrgent?.key ?? "");
    } catch (cause) { setError(userErrorMessage(cause, "Projecten konden niet geladen worden.")); }
    finally { setLoading(false); }
  }, [selectedProjectKey]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { if (selectedProjectKey) setSelected(selectedProjectKey); }, [selectedProjectKey]);
  useEffect(() => {
    try { window.localStorage.setItem(PROJECT_PREFERENCES_KEY, JSON.stringify({ query, health, environment, task, attentionOnly, sort } satisfies ProjectPreferences)); } catch { /* local presentation preference only */ }
  }, [attentionOnly, environment, health, query, sort, task]);

  const environments = useMemo(() => [...new Set(projects.map((item) => item.environment).filter((value): value is string => Boolean(value)))].sort(), [projects]);
  const tasks = useMemo(() => [...new Set(projects.flatMap((item) => item.requirements.map((requirement) => requirement.capability)))].sort(), [projects]);
  const visible = useMemo(() => projects.filter((item) => projectMatches(item, query, health, environment, task, attentionOnly)).sort((a, b) => {
    if (sort === "attention") return statusRank(projectHealth(a)) - statusRank(projectHealth(b)) || a.name.localeCompare(b.name);
    if (sort === "recent") return updatedAt(b) - updatedAt(a) || a.name.localeCompare(b.name);
    if (sort === "production") return Number((b.environment ?? "").toLowerCase() === "production") - Number((a.environment ?? "").toLowerCase() === "production") || a.name.localeCompare(b.name);
    return a.name.localeCompare(b.name);
  }), [projects, query, health, environment, task, attentionOnly, sort]);
  const project = projects.find((item) => item.key === selected) ?? visible[0] ?? null;

  const issues = useMemo(() => {
    if (!project) return [];
    const seen = new Set<string>();
    return project.requirements.flatMap((requirement) => requirement.blockers.map((message) => ({ requirement, message }))).filter((item) => {
      const key = `${item.requirement.capability}:${blockerLabel(item.message)}`;
      if (seen.has(key)) return false; seen.add(key); return true;
    });
  }, [project]);

  const activity = useMemo(() => {
    if (!project) return [];
    return project.clients.filter((client) => client.last_used_at).map((client) => ({ at: client.last_used_at as string, text: `${client.name} gebruikte ${client.allowed_capabilities.map(capabilityLabel).join(", ")}` })).sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).slice(0, 8);
  }, [project]);

  return <><div className="project-first-layout">
    <section className="project-index panel-flat" aria-label="Projecten">
      <div className="project-index-heading"><h2 className="visually-hidden">Projecten</h2><span className="result-count">{visible.length === projects.length ? `${projects.length} ${projects.length === 1 ? "project" : "projecten"}` : `${visible.length} van ${projects.length} projecten`}</span><div className="project-index-actions">{role !== "viewer" ? <button className="primary-action" onClick={() => setWizardOpen(true)}>Nieuw project</button> : null}</div></div>
      <div className="project-search"><Search size={16} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Zoek project, AI-taak of model…" aria-label="Projecten zoeken" /></div>
      <details className="project-filters"><summary><Filter size={14} />Filteren en sorteren</summary><div className="project-filter-grid">
        <label>Status<select value={health} onChange={(event) => setHealth(event.target.value)}><option value="">Alle statussen</option>{(["healthy", "attention", "blocked", "incomplete", "unavailable"] as const).map((value) => <option key={value} value={value}>{projectHealthLabel(value)}</option>)}</select></label>
        <label>Omgeving<select value={environment} onChange={(event) => setEnvironment(event.target.value)}><option value="">Alle omgevingen</option>{environments.map((value) => <option key={value} value={value}>{environmentLabel(value)}</option>)}</select></label>
        <label>AI-taak<select value={task} onChange={(event) => setTask(event.target.value)}><option value="">Alle AI-taken</option>{tasks.map((value) => <option key={value} value={value}>{capabilityLabel(value)}</option>)}</select></label>
        <label>Sorteren<select value={sort} onChange={(event) => setSort(event.target.value as Sort)}><option value="attention">Aandacht eerst</option><option value="name">Naam</option><option value="recent">Recent gebruikt</option><option value="production">Productie eerst</option></select></label>
        <label className="checkbox-row"><input type="checkbox" checked={attentionOnly} onChange={(event) => setAttentionOnly(event.target.checked)} />Alleen aandacht nodig</label>
      </div></details>
      {loading && !projects.length ? <div className="list-skeleton" role="status" aria-label="Projecten laden">{[0, 1, 2].map((item) => <span key={item} aria-hidden="true" />)}</div> : null}
      {error ? <div className="error-banner" role="alert"><strong>Projecten niet geladen</strong><span>{error}</span><button onClick={() => void load()}>Opnieuw proberen</button></div> : null}
      <div className="project-list" role="list">
        {visible.map((item) => {
          const itemHealth = projectHealth(item);
          return <button key={item.id} className={`project-list-item ${item.key === project?.key ? "selected" : ""}`} onClick={() => { setSelected(item.key); window.location.hash = `#/projects/${encodeURIComponent(item.key)}`; }} role="listitem">
            <span className="project-list-copy"><strong>{item.name}</strong><small>{environmentLabel(item.environment)} · {item.requirements.length} {item.requirements.length === 1 ? "AI-taak" : "AI-taken"}</small><span>{item.requirements.slice(0, 2).map((requirement) => requirement.serving_model?.display_name ?? capabilityLabel(requirement.capability)).join(" · ")}{item.requirements.length > 2 ? ` +${item.requirements.length - 2}` : ""}</span></span>
            <span className={`status-pill health-${itemHealth}`}>{projectHealthLabel(itemHealth)}</span><ChevronRight size={15} />
          </button>;
        })}
        {!loading && !error && projects.length > 0 && !visible.length ? <div className="simple-empty"><Search size={19} /><div><strong>Geen projecten gevonden</strong><p>Pas de zoekopdracht of filters aan.</p></div></div> : null}
        {!loading && !error && !projects.length ? <div className="simple-empty"><Sparkles size={19} /><div><strong>Nog geen projecten</strong><p>{role !== "viewer" ? "Maak een project aan om AI-taken aan een model te koppelen." : "Een operator kan een eerste project aanmaken."}</p></div></div> : null}
      </div>
    </section>

    <main className="project-detail">
      {!project ? (loading || error || !projects.length ? null : <section className="project-empty-state"><Sparkles size={24} /><h2>Kies een project</h2><p>Je ziet hier de AI-taken, actieve modellen en concrete vervolgstappen.</p></section>) : <>
        <header className="project-detail-header">
          <div><span className="eyebrow">{environmentLabel(project.environment)}</span><h1>{project.name}</h1><p>{project.description || "Modelbeheer voor dit project."}</p></div>
          <div className={`project-health-summary health-${projectHealth(project)}`}>{projectHealth(project) === "healthy" ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}<div><strong>{projectHealthLabel(projectHealth(project))}</strong><small>{projectHealth(project) === "healthy" ? `${project.requirements.length} ${project.requirements.length === 1 ? "AI-taak" : "AI-taken"} actief` : (() => { const count = issues.length || project.requirements.filter(requirementAttention).length; return `${count} ${count === 1 ? "punt" : "punten"} om op te volgen`; })()}</small></div></div>
        </header>

        {issues.length ? <section className="attention-section"><div className="simple-section-heading"><div><h2>Wat nu te doen</h2></div></div><div className="issue-list">{issues.map(({ requirement, message }) => <article key={`${requirement.id}:${message}`} className="project-issue"><AlertTriangle size={17} /><div><strong>{capabilityLabel(requirement.capability)}</strong><p>{blockerLabel(message)}</p></div><button className="quiet-action" onClick={() => onNavigate(requirement.deployment_id ? "capabilities" : "models")}>{blockerAction(message)}<ArrowRight size={14} /></button></article>)}</div></section> : null}

        <section className="project-task-section"><div className="simple-section-heading"><div><h2>AI-taken</h2></div></div>
          <div className="project-task-stack">{project.requirements.map((requirement) => <article key={requirement.id} className="project-task-card">
            <div className="project-task-top"><div><span className={`status-pill ${requirementAttention(requirement) ? "attention" : "healthy"}`}>{requirementAttention(requirement) ? "Aandacht nodig" : "In orde"}</span><h3>{capabilityLabel(requirement.capability)}</h3><p>{capabilityPurpose(requirement.capability)}</p></div><span className="task-state">{stateLabel(requirement.state)}</span></div>
            <div className="active-model-row"><div><span>Actief model</span><button className="model-link" disabled={!requirement.serving_model} onClick={() => requirement.serving_model && onNavigate("models", `#/models/${requirement.serving_model.model_id}`)}>{requirement.serving_model?.display_name ?? "Nog geen volledig model bekend"}<ChevronRight size={14} /></button><small>{requirement.serving_model?.resolved_commit_sha ? `Versie ${shortIdentity(requirement.serving_model.resolved_commit_sha)}` : stateLabel(requirement.deployment_health)}</small></div><details className="why-model"><summary>Waarom gebruikt dit project dit model?</summary><p>Dit is de huidige stabiele deployment voor {capabilityLabel(requirement.capability)}. De applicatie bindt aan de AI-taak, niet aan een hardcoded modelpad; daardoor kan ModelForge gecontroleerd wisselen zonder de applicatie onnodig te wijzigen.</p></details></div>
            {requirement.blockers.length ? <div className="inline-task-issues">{[...new Set(requirement.blockers.map(blockerLabel))].map((message) => <span key={message}><AlertTriangle size={13} />{message}</span>)}</div> : null}
            <ModelChangeCasePanel project={project} requirement={requirement} role={role} requestedChangeId={selectedChangeId} onNavigate={onNavigate} />
            <details className="technical-details"><summary>Technische details</summary><dl><div><dt>Capability-ID</dt><dd><code>{requirement.capability}</code></dd></div><div><dt>Projectbinding</dt><dd><code>{requirement.id}</code></dd></div><div><dt>Deployment</dt><dd><code>{requirement.deployment_id ?? "geen"}</code></dd></div></dl></details>
          </article>)}</div>
        </section>

        <section className="project-secondary-grid">
          <div className="project-activity"><div className="simple-section-heading"><div><h2 className="micro-label">Recente activiteit</h2></div></div>{activity.length ? <ol>{activity.map((item) => <li key={`${item.at}:${item.text}`}><Activity size={14} /><div><strong>{item.text}</strong><time>{formatDateTime(item.at)}</time></div></li>)}</ol> : <p>Er is nog geen recente projectactiviteit geregistreerd.</p>}</div>
          <div className="project-access-summary"><div className="simple-section-heading"><div><h2 className="micro-label">Applicatietoegang</h2></div></div>{project.clients.length ? project.clients.map((client) => { const health = credentialHealth(client); return <div key={client.id} className={`credential-health ${health}`}><KeyRound size={15} /><div><strong>{client.name}</strong><small>{credentialHealthLabels[health]}{client.credential_expires_at ? ` · verloopt ${formatDate(client.credential_expires_at)}` : ""}</small></div></div>; }) : <p>Nog geen applicatietoegang ingesteld.</p>}</div>
        </section>

        <details className="project-settings-secondary"><summary><Settings2 size={15} />Projectinstellingen & applicatietoegang</summary><p>Hier staan de minder frequente instellingen, credentialrotatie en technische koppeldetails.</p><ProjectsWorkspace role={role} /></details>
      </>}
    </main>
  </div>{wizardOpen ? <ProjectOnboardingWizard onClose={() => setWizardOpen(false)} onCompleted={(created) => { setWizardOpen(false); window.location.hash = `#/projects/${encodeURIComponent(created.key)}`; }} /> : null}</>;
}
