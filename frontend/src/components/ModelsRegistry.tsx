import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, Archive, Boxes, CheckCircle2, ChevronRight, Clock3, HardDrive,
  RefreshCw, Search, Sparkles, Trash2,
} from "lucide-react";

import { ApiError, api } from "../lib/api";
import { modelUsageFromProjects } from "../lib/model-management";
import { lifecycleLabel, shortIdentity, stateLabel, userErrorMessage } from "../lib/user-language";
import type { ModelChangeCase } from "../model-management-types";
import type { ModelInstallationRationale, ModelSummary, ModelUpdateNotice } from "../types";
import { SafetyDialog } from "./SafetyDialog";
import { formatDecimal, formatDateTime } from "../lib/format";

type View = "all" | "production" | "updates" | "problems" | "unused" | "cleanup" | "candidates";
type UserStatus = "active" | "standby" | "downloaded" | "remote" | "problem";
const MODEL_PREFERENCES_KEY = "modelforge.model-library-preferences";
type ModelPreferences = { view: View; query: string; family: string; groupFamilies: boolean };
const MODEL_PAGE_SIZE = 100;

function readModelPreferences(): ModelPreferences {
  try {
    const value = JSON.parse(window.localStorage.getItem(MODEL_PREFERENCES_KEY) ?? "{}") as Partial<ModelPreferences>;
    return { view: ["all", "production", "updates", "problems", "unused", "cleanup", "candidates"].includes(value.view ?? "") ? value.view as View : "all", query: typeof value.query === "string" ? value.query : "", family: typeof value.family === "string" ? value.family : "", groupFamilies: value.groupFamilies !== false };
  } catch { return { view: "all", query: "", family: "", groupFamilies: true }; }
}

type LibraryItem = {
  model: ModelSummary;
  rationale: ModelInstallationRationale | null;
  projects: string[];
  projectLinks: Array<{ key: string; name: string }>;
  activeProjects: string[];
  lastUsedAt: string | null;
  status: UserStatus;
  storageBytes: number;
  update: ModelUpdateNotice | null;
  changes: ModelChangeCase[];
  cleanup: boolean;
  family: string;
};

const views: Array<{ key: View; label: string }> = [
  { key: "all", label: "Alle modellen" },
  { key: "production", label: "Productiemodellen" },
  { key: "updates", label: "Updates beschikbaar" },
  { key: "problems", label: "Problemen" },
  { key: "unused", label: "Ongebruikte modellen" },
  { key: "cleanup", label: "Kan worden opgeruimd" },
  { key: "candidates", label: "Kandidaten" },
];

function formatBytes(value: number): string {
  if (value <= 0) return "Niet lokaal";
  if (value < 1024 ** 2) return `${formatDecimal(value / 1024, 1)} KiB`;
  if (value < 1024 ** 3) return `${formatDecimal(value / 1024 ** 2, 1)} MiB`;
  return `${formatDecimal(value / 1024 ** 3, 2)} GiB`;
}
function date(value: string | null): string { return value ? formatDateTime(value) : "Nog niet gebruikt"; }
function statusLabel(value: UserStatus): string {
  return { active: "Actief", standby: "Stand-by", downloaded: "Alleen gedownload", remote: "Niet lokaal beschikbaar", problem: "Probleem" }[value];
}
function family(model: ModelSummary): string {
  const explicit = model.interpretation_metadata?.model_family;
  if (typeof explicit === "string" && explicit.trim()) return explicit.trim();
  return model.display_name.replace(/\b(?:v?\d+(?:\.\d+)*|base|small|large|xl|xxl|\d+[bmk])\b/gi, "").replace(/[\s_-]+/g, " ").trim() || model.display_name;
}
function hashModelId(): string | null {
  const path = window.location.hash.replace(/^#\/?/, "").split("?", 1)[0];
  return path.startsWith("models/") ? decodeURIComponent(path.split("/")[1] ?? "") || null : null;
}

async function loadAllModels(): Promise<ModelSummary[]> {
  const firstPage = await api.models(`page=1&page_size=${MODEL_PAGE_SIZE}`);
  const models = [...firstPage.items];
  for (let page = 2; page <= firstPage.pages; page += 1) {
    const nextPage = await api.models(`page=${page}&page_size=${MODEL_PAGE_SIZE}`);
    if (
      nextPage.page !== page
      || nextPage.page_size !== MODEL_PAGE_SIZE
      || nextPage.total !== firstPage.total
      || nextPage.pages !== firstPage.pages
    ) {
      throw new Error("De modellijst veranderde tijdens het laden. Vernieuw om de volledige lijst opnieuw op te halen.");
    }
    models.push(...nextPage.items);
  }
  if (new Set(models.map((model) => model.id)).size !== firstPage.total) {
    throw new Error("De modellijst veranderde tijdens het laden. Vernieuw om de volledige lijst opnieuw op te halen.");
  }
  return models;
}

export function ModelsRegistry() {
  const [items, setItems] = useState<LibraryItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(hashModelId);
  const [view, setView] = useState<View>(() => readModelPreferences().view);
  const [query, setQuery] = useState(() => readModelPreferences().query);
  const [familyFilter, setFamilyFilter] = useState(() => readModelPreferences().family);
  const [groupFamilies, setGroupFamilies] = useState(() => readModelPreferences().groupFamilies);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<LibraryItem | null>(null);
  const [deleteConfirmed, setDeleteConfirmed] = useState(false);
  const [deletePending, setDeletePending] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const [models, rationales, projects, notices, changePage] = await Promise.all([
        loadAllModels(), api.installationRationale(), api.projectWorkspace(), api.modelUpdateNotices(), api.modelChanges(),
      ]);
      const rationaleMap = new Map(rationales.map((value) => [value.model_id, value]));
      const next = models.map((model): LibraryItem => {
        const rationale = rationaleMap.get(model.id) ?? null;
        const projectLinks = projects.filter((project) => project.requirements.some((requirement) => requirement.serving_model?.model_id === model.id)).map((project) => ({ key: project.key, name: project.name }));
        const projectNames = projectLinks.map((project) => project.name);
        const activeProjects = rationale ? Array.from(new Set(rationale.dependencies.flatMap((dependency) => dependency.active_project_consumers))) : modelUsageFromProjects(model.id, projects);
        const projectKeys = new Set(projectLinks.map((project) => project.key));
        const lastUsedCandidates = projects.filter((project) => projectKeys.has(project.key)).flatMap((project) => project.clients.map((client) => client.last_used_at).filter((value): value is string => Boolean(value)));
        const lastUsedAt = lastUsedCandidates.sort((a, b) => Date.parse(b) - Date.parse(a))[0] ?? null;
        const openChanges = changePage.items.filter((change) => !change.closed_at && (change.current.model_id === model.id || change.candidate?.model_id === model.id));
        const update = notices.find((notice) => notice.model_id === model.id && notice.status === "new") ?? null;
        const lifecycle = model.lifecycle.toLowerCase();
        const problem = ["rejected", "incompatible", "security_blocked", "license_blocked"].includes(lifecycle);
        const installed = Boolean(rationale?.installed);
        const status: UserStatus = problem ? "problem" : activeProjects.length ? "active" : projectNames.length ? "standby" : installed ? "downloaded" : "remote";
        const cleanup = Boolean(rationale?.can_delete && installed && !projectNames.length && !openChanges.length);
        return { model, rationale, projects: projectNames, projectLinks, activeProjects, lastUsedAt, status, storageBytes: rationale?.installed_bytes ?? 0, update, changes: openChanges, cleanup, family: family(model) };
      });
      setItems(next);
      const deep = hashModelId();
      setSelectedId((current) => deep && next.some((item) => item.model.id === deep) ? deep : current && next.some((item) => item.model.id === current) ? current : next[0]?.model.id ?? null);
    } catch (cause) { setError(userErrorMessage(cause, "De modellen konden niet geladen worden.")); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    try { window.localStorage.setItem(MODEL_PREFERENCES_KEY, JSON.stringify({ view, query, family: familyFilter, groupFamilies } satisfies ModelPreferences)); } catch { /* local presentation preference only */ }
  }, [familyFilter, groupFamilies, query, view]);
  useEffect(() => {
    const listener = () => { const deep = hashModelId(); if (deep) setSelectedId(deep); };
    window.addEventListener("hashchange", listener); return () => window.removeEventListener("hashchange", listener);
  }, []);

  const families = useMemo(() => [...new Set(items.map((item) => item.family))].sort(), [items]);
  const filtered = useMemo(() => items.filter((item) => {
    const search = query.trim().toLowerCase();
    if (search && ![item.model.display_name, item.model.key, item.model.upstream_source, item.family, ...item.projects].some((value) => value.toLowerCase().includes(search))) return false;
    if (familyFilter && item.family !== familyFilter) return false;
    if (view === "production" && !item.activeProjects.length) return false;
    if (view === "updates" && !item.update) return false;
    if (view === "problems" && item.status !== "problem") return false;
    if (view === "unused" && item.projects.length) return false;
    if (view === "cleanup" && !item.cleanup) return false;
    if (view === "candidates" && !item.changes.some((change) => change.candidate?.model_id === item.model.id)) return false;
    return true;
  }), [items, query, familyFilter, view]);
  const grouped = useMemo(() => groupFamilies ? [...new Set(filtered.map((item) => item.family))].sort().map((name) => ({ name, items: filtered.filter((item) => item.family === name) })) : [{ name: "Modellen", items: filtered }], [filtered, groupFamilies]);
  const cleanupConfirmed = !loading && !error;
  const selected = items.find((item) => item.model.id === selectedId) ?? null;

  async function remove() {
    if (!pendingDelete || deletePending || !cleanupConfirmed) return;
    setDeletePending(true); setDeleteError(null);
    try { await api.deleteModel(pendingDelete.model.id); setPendingDelete(null); setDeleteConfirmed(false); await load(); }
    catch (cause) {
      if (cause instanceof ApiError && cause.status === 409) setDeleteError("ModelForge blokkeert verwijderen omdat er nog een afhankelijkheid bestaat. Vernieuw de pagina om het actuele gebruik te zien.");
      else setDeleteError(cause instanceof Error ? cause.message : "Verwijderen is mislukt.");
    } finally { setDeletePending(false); }
  }

  function select(item: LibraryItem) { setSelectedId(item.model.id); window.location.hash = `#/models/${item.model.id}`; }

  return <><div className={`model-library-layout${selected ? "" : " no-detail"}`}>
    <section className="model-library-list panel-flat">
      <h2 className="visually-hidden">Modellen</h2>
      <div className="saved-view-tabs" role="tablist" aria-label="Opgeslagen weergaven">{views.map((option) => <button role="tab" aria-selected={view === option.key} className={view === option.key ? "active" : ""} key={option.key} onClick={() => setView(option.key)}>{option.label}<span>{option.key === "all" ? items.length : option.key === "production" ? items.filter((item) => item.activeProjects.length).length : option.key === "updates" ? items.filter((item) => item.update).length : option.key === "problems" ? items.filter((item) => item.status === "problem").length : option.key === "unused" ? items.filter((item) => !item.projects.length).length : option.key === "cleanup" ? items.filter((item) => item.cleanup).length : items.filter((item) => item.changes.some((change) => change.candidate?.model_id === item.model.id)).length}</span></button>)}</div>
      <div className="model-library-filters"><label className="project-search"><Search size={15} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Zoek model, familie of project…" aria-label="Modellen zoeken" /></label><select value={familyFilter} onChange={(event) => setFamilyFilter(event.target.value)} aria-label="Modelfamilie"><option value="">Alle families</option>{families.map((value) => <option key={value} value={value}>{value}</option>)}</select><label className="checkbox-row"><input type="checkbox" checked={groupFamilies} onChange={(event) => setGroupFamilies(event.target.checked)} />Groepeer families</label><button className="icon-action" disabled={loading} onClick={() => void load()} aria-label="Modellen vernieuwen" title="Vernieuwen"><RefreshCw size={14} className={loading ? "spin" : ""} /></button></div>
      {error ? <div className="error-banner" role="alert"><strong>{items.length ? "Vernieuwen mislukt" : "Modellen niet geladen"}</strong><span>{error}</span>{items.length ? <span>Laatst bekende gegevens. Opruimen kan pas na een geslaagde vernieuwing.</span> : null}<button onClick={() => void load()}>Opnieuw proberen</button></div> : null}
      {loading && !items.length ? <div className="list-skeleton" role="status" aria-label="Modellen laden">{[0, 1, 2, 3].map((item) => <span key={item} aria-hidden="true" />)}</div> : null}
      <div className="model-family-groups">{grouped.map((group) => <section key={group.name}><header><strong>{group.name}</strong><span>{group.items.length}</span></header>{group.items.map((item) => <button key={item.model.id} className={`model-library-row ${selectedId === item.model.id ? "selected" : ""}`} onClick={() => select(item)}><span className={`model-status-icon ${item.status}`}>{item.status === "problem" ? <AlertTriangle size={15} /> : item.status === "active" ? <CheckCircle2 size={15} /> : <Boxes size={15} />}</span><span className="model-row-main"><strong>{item.model.display_name}</strong><small>{statusLabel(item.status)}{item.activeProjects.length ? ` · ${item.activeProjects.join(", ")}` : item.projects.length ? ` · ${item.projects.join(", ")}` : ""}</small></span><span className="model-row-meta"><strong>{formatBytes(item.storageBytes)}</strong><small>{item.lastUsedAt ? `Laatst gebruikt ${date(item.lastUsedAt)}` : item.update ? "Update beschikbaar" : "Geen recent gebruik"}</small></span>{item.update ? <span className="status-pill attention"><Sparkles size={12} />Update</span> : cleanupConfirmed && item.cleanup ? <span className="status-pill healthy">Opruimbaar</span> : null}<ChevronRight size={15} /></button>)}</section>)}</div>
      {!loading && !error && !filtered.length ? <div className="simple-empty"><Search size={18} /><div><strong>Geen modellen in deze weergave</strong><p>{items.length ? "Pas filters aan of zoek een andere term." : "Het register is nog leeg. Nieuwe modellen komen binnen via Ontdekken."}</p></div></div> : null}
    </section>

    <section className="model-library-detail">
      {!selected ? (loading || error || !items.length ? null : <div className="registry-placeholder"><Boxes size={20} /><p>Kies links een model om gebruik, opslag en veilige acties te zien.</p></div>) : <>
        <article className="model-detail-hero panel-flat"><div><span className="eyebrow">{selected.family}</span><h2>{selected.model.display_name}</h2><p>{selected.model.description ?? "Geen beschrijving toegevoegd."}</p></div><span className={`status-pill model-${selected.status}`}>{selected.status === "problem" ? <AlertTriangle size={13} /> : <CheckCircle2 size={13} />}{statusLabel(selected.status)}</span></article>

        <section className="model-detail-summary">
          <div><HardDrive size={17} /><span>Lokale opslag</span><strong>{formatBytes(selected.storageBytes)}</strong></div>
          <div><Clock3 size={17} /><span>Laatst gebruikt</span><strong>{date(selected.lastUsedAt)}</strong></div>
          <div><Boxes size={17} /><span>Projecten</span><strong>{selected.projects.length}</strong></div>
          <div><Sparkles size={17} /><span>Update</span><strong>{selected.update ? "Beschikbaar" : "Geen nieuwe"}</strong></div>
        </section>

        <section className="model-project-usage"><div className="simple-section-heading"><div><span className="eyebrow">Waar wordt dit model gebruikt?</span><h3>{selected.projects.length ? "Projectgebruik" : "Niet gekoppeld aan een project"}</h3></div></div>{selected.projectLinks.length ? <div className="project-chip-list">{selected.projectLinks.map((project) => <button key={project.key} onClick={() => { window.location.hash = `#/projects/${encodeURIComponent(project.key)}`; }}>{project.name}<ChevronRight size={13} /></button>)}</div> : <p>Dit model wordt momenteel niet door een project gebruikt.</p>}</section>

        {selected.changes.length ? <section className="model-pending-changes"><div className="simple-section-heading"><div><span className="eyebrow">Openstaande wijzigingen</span><h3>Actieve dossiers</h3></div></div>{selected.changes.map((change) => <button key={change.id} onClick={() => { window.location.hash = `#/changes/${change.id}`; }}><Sparkles size={15} /><span><strong>{change.project_name}</strong><small>{change.next_action}</small></span><ChevronRight size={14} /></button>)}</section> : null}

        {selected.update ? <section className="model-update-callout"><Sparkles size={18} /><div><strong>Er is een nieuwere upstream-versie gevonden</strong><p>Dat is nog geen kwaliteitsbewijs. Controleer bron, hardwarefit en prestaties voordat je een modelwijziging maakt.</p></div><button className="standalone-action" onClick={() => { window.location.hash = "#/updates"; }}>Update bekijken <ChevronRight size={14} /></button></section> : null}

        {cleanupConfirmed && selected.cleanup ? <section className="cleanup-callout"><Archive size={18} /><div><strong>Dit model kan veilig worden opgeruimd</strong><p>Het gebruikt {formatBytes(selected.storageBytes)} lokale opslag, heeft geen projectgebruik en zit niet in een actieve modelwijziging.</p></div><button className="danger-outline" onClick={() => { setDeleteConfirmed(false); setDeleteError(null); setPendingDelete(selected); }}><Trash2 size={14} />Verwijderen…</button></section> : cleanupConfirmed && selected.rationale?.installed && !selected.projects.length ? <section className="cleanup-callout warning"><AlertTriangle size={18} /><div><strong>Ongebruikt, maar nog niet veilig opruimbaar</strong><p>Er zijn technische afhankelijkheden of bewijsrecords die eerst opgelost moeten worden.</p></div></section> : null}

        <details className="technical-details model-technical-details"><summary>Technische modeldetails</summary><dl className="simple-tech-grid"><div><dt>Model-ID</dt><dd><code>{selected.model.id}</code></dd></div><div><dt>Bron</dt><dd>{selected.model.upstream_source}</dd></div><div><dt>Levenscyclus</dt><dd>{lifecycleLabel(selected.model.lifecycle)}</dd></div><div><dt>Verificatie</dt><dd>{stateLabel(selected.model.verification_status)}</dd></div><div><dt>Uitrolstatus</dt><dd>{stateLabel(selected.model.deployment_status)}</dd></div><div><dt>Versies</dt><dd>{selected.model.revision_count}</dd></div><div><dt>Bestanden</dt><dd>{selected.model.artifact_count}</dd></div><div><dt>Laatste wijziging</dt><dd>{formatDateTime(selected.model.updated_at)}</dd></div></dl>{selected.rationale?.dependencies.length ? <div className="technical-dependency-list">{selected.rationale.dependencies.map((dependency) => <div key={dependency.deployment_id}><strong>{dependency.capability}@{dependency.version}</strong><code>{shortIdentity(dependency.deployment_id)}</code><span>{dependency.production ? "Productie" : dependency.channel} · {dependency.project_consumers.join(", ") || "geen project"}</span></div>)}</div> : null}</details>
      </>}
    </section>
  </div>{pendingDelete ? <SafetyDialog idPrefix="delete-model" eyebrow="Permanente actie" title="Dit model verwijderen?" subject={pendingDelete.model.display_name} description="ModelForge controleert server-side opnieuw of het model echt nergens meer nodig is. De actie wordt geblokkeerd zodra een afhankelijkheid bestaat." facts={[{ label: "Lokale opslag", value: formatBytes(pendingDelete.storageBytes) }, { label: "Projecten", value: String(pendingDelete.projects.length) }, { label: "Openstaande wijzigingen", value: String(pendingDelete.changes.length) }]} acknowledgement="Ik begrijp dat de lokale modelregistratie en bestanden permanent verwijderd kunnen worden." confirmLabel="Definitief verwijderen" confirmIcon={<Trash2 size={14} />} acknowledged={deleteConfirmed} onAcknowledgedChange={setDeleteConfirmed} pending={deletePending} error={deleteError} errorTitle="Verwijderen geblokkeerd" closeLabel="Dialoogvenster sluiten" onCancel={() => setPendingDelete(null)} onConfirm={() => void remove()} /> : null}</>;
}
