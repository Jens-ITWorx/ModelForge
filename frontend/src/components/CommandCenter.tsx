import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowRight, CheckCircle2, Clock3, PanelBottomOpen, Plus, Sparkles } from "lucide-react";

import { useVisiblePolling } from "../lib/useVisiblePolling";
import { api } from "../lib/api";
import { buildChain, buildWorkList, type ChainLens } from "../lib/chain";
import { formatDateTime, formatNumber, formatRelative, formatTime } from "../lib/format";
import { Tick, useFreshIds, usePresence } from "../lib/motion";
import { capabilityLabel, modelChangeStatusLabel, userErrorMessage } from "../lib/user-language";
import type { ModelChangeCase, ProjectWorkspaceView } from "../model-management-types";
import type { CapabilityDeployment, HardwareState, ModelSummary, ModelUpdateNotice, SchedulerBudget } from "../types";
import { ChainInspector } from "./ChainInspector";
import { ChainMap, LensBar } from "./ChainMap";
import { ProjectOnboardingWizard } from "./ProjectOnboardingWizard";

type Props = {
  canCreateProject: boolean;
  modelTotal: number | null;
  models: ModelSummary[];
  hardware: HardwareState | null;
  deployments: CapabilityDeployment[];
  budgets: SchedulerBudget[];
  deploymentsLoaded: boolean;
  budgetsLoaded: boolean;
  lastUpdated: Date | null;
  refreshing: boolean;
  onRefresh: () => void | Promise<void>;
  onNavigate: (key: string, path?: string) => void;
  /** Lets the shell's status strip and ambient light reflect a failed project-status load. */
  onSummaryError?: (error: string | null) => void;
};

type ActivityItem = { id: string; at: string; text: string; projectKey: string };

const WORKLIST_VISIBLE = 5;
const ACTIVITY_VISIBLE = 4;

export function CommandCenter(props: Props) {
  const [workspaceProjects, setWorkspaceProjects] = useState<ProjectWorkspaceView[]>([]);
  const [notices, setNotices] = useState<ModelUpdateNotice[]>([]);
  const [changes, setChanges] = useState<ModelChangeCase[]>([]);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadedOnce, setLoadedOnce] = useState(false);
  const [refreshIndex, setRefreshIndex] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [lens, setLens] = useState<ChainLens>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [summaryAt, setSummaryAt] = useState<Date | null>(null);
  const [focusLaneIds, setFocusLaneIds] = useState<string[] | null>(null);
  const reloadSummary = useRef<() => void>(() => {});

  useEffect(() => {
    let alive = true;
    let pending = false;
    async function loadSummary() {
      if (pending) return;
      pending = true;
      try {
        const [projects, updates, changeList] = await Promise.all([api.projectWorkspace(), api.modelUpdateNotices(), api.modelChanges()]);
        if (!alive) return;
        setWorkspaceProjects(projects);
        setNotices(updates);
        setChanges(changeList.items);
        setError(null);
        setLoadedOnce(true);
        setSummaryAt(new Date());
      } catch (cause) {
        if (alive) { setError(userErrorMessage(cause, "Het overzicht kon niet volledig worden geladen.")); setErrorDetail(cause instanceof Error ? cause.message : null); }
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
  // Project status follows the strip's pace, so a failure surfaces within one strip cycle.
  useVisiblePolling(() => reloadSummary.current(), 20_000);
  const reportSummaryError = props.onSummaryError;
  useEffect(() => { reportSummaryError?.(error); }, [error, reportSummaryError]);
  useEffect(() => () => reportSummaryError?.(null), [reportSummaryError]);
  // Recency ("recent gebruikt") is measured against the moment the data the chain is built from landed,
  // so one poll means one chain build.
  const now = useMemo(() => Date.now(), [workspaceProjects, changes, props.deployments, props.hardware, props.budgets, props.lastUpdated]);

  // Closing the inspector returns focus to the node that opened it, so keyboard users keep their place.
  const lastSelected = useRef<string | null>(null);
  const closeInspector = useCallback(() => {
    const id = lastSelected.current;
    setSelectedId(null);
    window.requestAnimationFrame(() => {
      const target = id ? document.querySelector<HTMLElement>(`[data-node-id="${CSS.escape(id)}"]`) : null;
      (target ?? document.querySelector<HTMLElement>(".chain-frame"))?.focus({ preventScroll: true });
    });
  }, []);
  const select = useCallback((id: string | null) => {
    if (id) lastSelected.current = id;
    if (id) setSelectedId(id); else closeInspector();
  }, [closeInspector]);

  useEffect(() => {
    if (!selectedId && !detailsOpen) return;
    // Escape closes the innermost open layer first: the inspector, then the detail drawer.
    const handler = (event: KeyboardEvent) => {
      // A modal, or the session panel in the status strip, is the innermost layer and handles Escape itself.
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector('[aria-modal="true"], .strip-session[open]')) return;
      if (selectedId) closeInspector(); else setDetailsOpen(false);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [selectedId, detailsOpen, closeInspector]);

  function refresh() {
    setRefreshIndex((index) => index + 1);
    void props.onRefresh();
  }

  const chain = useMemo(() => buildChain({
    projects: workspaceProjects, deployments: props.deployments, deploymentsLoaded: props.deploymentsLoaded,
    hardware: props.hardware, budgets: props.budgets, changes, now,
  }), [workspaceProjects, props.deployments, props.deploymentsLoaded, props.hardware, props.budgets, changes, now]);

  const selectedNode = selectedId ? chain.nodes.get(selectedId) ?? null : null;
  const inspector = usePresence(selectedNode);
  const drawer = usePresence(detailsOpen ? true : null);
  useEffect(() => { if (selectedId && !chain.nodes.has(selectedId)) closeInspector(); }, [chain, selectedId, closeInspector]);

  const newUpdates = useMemo(() => notices.filter((notice) => notice.status === "new"), [notices]);
  const workItems = useMemo(() => buildWorkList(chain, workspaceProjects, newUpdates,
    (modelId) => props.models.find((model) => model.id === modelId)?.display_name ?? null), [chain, workspaceProjects, newUpdates, props.models]);

  const freshItems = useFreshIds(useMemo(() => workItems.map((item) => item.id), [workItems]));

  const activity = useMemo<ActivityItem[]>(() => {
    const clientActivity = workspaceProjects.flatMap((project) => project.clients.filter((client) => client.last_used_at).map((client) => ({ id: `client-${client.id}-${client.last_used_at}`, at: client.last_used_at as string, projectKey: project.key, text: `${project.name} gebruikte ${client.allowed_capabilities.map(capabilityLabel).join(", ")}` })));
    const changeActivity = changes.map((change) => ({ id: `change-${change.id}-${change.updated_at}`, at: change.updated_at, projectKey: change.project_key, text: `${change.project_name}: ${capabilityLabel(change.capability)} — ${modelChangeStatusLabel(change.status)}` }));
    return [...clientActivity, ...changeActivity].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).slice(0, 10);
  }, [workspaceProjects, changes]);

  function openHash(hash: string) { window.location.hash = hash.startsWith("#") ? hash.slice(1) : hash; }

  const summaryReady = loadedOnce;
  // Source caveats live in the detail drawer; the drawer button carries a signal pip while any exist.
  const detailNotes = [
    ...(summaryReady && !props.deploymentsLoaded ? [props.deployments.length ? "Routegegevens konden niet worden bijgewerkt; de laatst bekende stand wordt getoond." : "Routegegevens zijn niet geladen; routes tonen alleen wat het project zelf meldt."] : []),
    ...(summaryReady && !props.budgetsLoaded ? [props.budgets.length ? "Het GPU-plannerbudget kon niet worden bijgewerkt; de laatst bekende stand wordt getoond." : "Het GPU-plannerbudget is niet geladen."] : []),
    ...(summaryReady && chain.counts.unboundRoutes ? [`${chain.counts.unboundRoutes} ${chain.counts.unboundRoutes === 1 ? "route is" : "routes zijn"} aan geen enkel project gekoppeld.`] : []),
  ];
  const emptyChain = <div className="chain-empty-copy">
    <span className="micro-label">Nog geen projecten</span>
    <p>Een project koppelt zijn AI-taken via een route aan een model en een GPU. Zodra er een project is, verschijnt die keten hier, met elke ontbrekende schakel zichtbaar.</p>
    {props.canCreateProject ? <button type="button" className="primary-action" onClick={() => setWizardOpen(true)}>Eerste project instellen <ArrowRight size={14} /></button> : <p className="chain-empty-hint">Een operator of beheerder kan het eerste project aanmaken.</p>}
  </div>;

  return <>
    <div className="forge-overview">
      {error ? <div className="error-banner" role="alert"><strong>Projectstatus niet beschikbaar</strong><span title={errorDetail ?? undefined}>{error}{loadedOnce ? " De laatst geladen keten blijft zichtbaar." : ""}</span><button onClick={refresh}>Opnieuw proberen</button></div> : null}

      {summaryReady && chain.counts.tasks ? <p className="overview-statement">{chainStatement(chain.counts.capacity, chain.counts.tasks)} <span>{workItems.length ? `${formatNumber(workItems.length)} ${workItems.length === 1 ? "punt wacht" : "punten wachten"} op jou.` : "Niets wacht op jou."}</span></p> : null}

      <section className="forge-section chain-section" aria-labelledby="overview-chain-title">
        <div className="section-head">
          <div className="section-title">
            <h2 id="overview-chain-title">Keten</h2>
            {!summaryReady && loading ? <span className="section-meta">Keten laden…</span> : null}
          </div>
          <div className="section-tools">
            {summaryReady && workspaceProjects.length ? <LensBar model={chain} lens={lens} onLens={(next) => { setLens(next); setFocusLaneIds(null); }} /> : null}
            <button type="button" className={`icon-action text-action${detailNotes.length ? " has-signal" : ""}`} aria-expanded={detailsOpen} aria-controls="chain-details" title="Ketendetails: totalen, register en bronstatus" onClick={() => setDetailsOpen((value) => !value)}><PanelBottomOpen size={14} /><span>Details</span>{detailNotes.length ? <span className="signal-pip" aria-hidden="true" /> : null}</button>
            {props.canCreateProject && summaryReady && workspaceProjects.length ? <button type="button" className="icon-action" aria-label="Nieuw project" title="Nieuw project" onClick={() => setWizardOpen(true)}><Plus size={14} /></button> : null}
          </div>
        </div>

        {drawer.shown ? <div id="chain-details" className={`detail-drawer${drawer.leaving ? " leaving" : ""}`} role="region" aria-label="Ketendetails" inert={drawer.leaving || undefined}>
          <dl>
            <div><dt>Keten</dt><dd>{summaryReady ? `${formatNumber(chain.counts.projects)} projecten · ${formatNumber(chain.counts.tasks)} AI-taken · ${formatNumber(chain.counts.routes)} routes · ${formatNumber(chain.counts.models)} modellen · ${formatNumber(chain.counts.gpus)} GPU` : "nog niet bevestigd"}</dd></div>
            <div><dt>Gebruik</dt><dd>{summaryReady ? `${formatNumber(chain.counts.live)} van ${formatNumber(chain.counts.tasks)} AI-taken recent gebruikt (laatste 5 min)` : "nog niet bevestigd"}</dd></div>
            <div><dt>Register</dt><dd><button type="button" className="meta-link" onClick={() => props.onNavigate("models")}>{props.modelTotal === null ? "Modellen: nog niet bevestigd" : `${formatNumber(props.modelTotal)} modellen in register`}</button></dd></div>
            <div><dt>Projectstatus</dt><dd>{summaryAt ? `bijgewerkt ${formatTime(summaryAt)}` : "nog niet geladen"} <button type="button" className="meta-link" disabled={props.refreshing} onClick={refresh}>{props.refreshing ? "Vernieuwen…" : "Vernieuwen"}</button></dd></div>
            {detailNotes.map((note) => <div key={note} className="detail-note"><dt>Let op</dt><dd>{note}</dd></div>)}
          </dl>
        </div> : null}

        {summaryReady ? <div className={inspector.shown ? "chain-layout with-inspector" : "chain-layout"}>
          <ChainMap model={chain} lens={lens} selectedId={selectedId} focusLaneIds={focusLaneIds} onSelect={select} empty={emptyChain} />
          {inspector.shown ? <ChainInspector node={inspector.shown} model={chain} now={now} leaving={inspector.leaving} onSelect={select} onNavigate={props.onNavigate} onClose={closeInspector} /> : null}
        </div> : loading ? <ChainSkeleton /> : <div className="chain-placeholder" role="status">De keten kan pas getoond worden wanneer de projectstatus geladen is. Projecten, modellen en hardware blijven bereikbaar via het menu.</div>}
      </section>

      {summaryReady && (workspaceProjects.length || workItems.length) ? <div className="forge-split">
        <section className="forge-section" aria-labelledby="overview-work-title">
          <div className="section-head"><div className="section-title"><h2 id="overview-work-title">Werklijst</h2>{workItems.length > WORKLIST_VISIBLE ? <span className="section-meta"><Tick value={workItems.length} /> open</span> : null}</div></div>
          {!workItems.length ? <div className="forge-empty ok"><CheckCircle2 size={16} aria-hidden="true" /><div><strong>Geen openstaande acties</strong></div></div>
            : <ul className="work-list" onMouseLeave={() => setFocusLaneIds(null)}>
              {workItems.slice(0, WORKLIST_VISIBLE).map((item) => <li key={item.id}>
                <button type="button" className={`work-item kind-${item.kind}${freshItems.has(item.id) ? " fresh" : ""}`} onClick={() => openHash(item.hash)}
                  onMouseEnter={() => setFocusLaneIds(item.laneIds.length ? item.laneIds : null)} onFocus={() => setFocusLaneIds(item.laneIds.length ? item.laneIds : null)} onBlur={() => setFocusLaneIds(null)}>
                  {item.kind === "attention" || item.kind === "project" ? <AlertTriangle size={14} aria-hidden="true" /> : item.kind === "update" ? <Sparkles size={14} aria-hidden="true" /> : <Clock3 size={14} aria-hidden="true" />}
                  <span><span className="work-line"><strong>{item.title}</strong>{item.context ? <span className="work-context">{item.context}</span> : null}</span><small>{item.detail}</small></span><ArrowRight size={13} aria-hidden="true" />
                </button>
              </li>)}
              {workItems.length > WORKLIST_VISIBLE ? <li className="work-more"><button type="button" className="meta-link" onClick={() => props.onNavigate("projects")}>Nog {workItems.length - WORKLIST_VISIBLE} in Projecten</button></li> : null}
            </ul>}
        </section>

        <section className="forge-section" aria-labelledby="overview-activity-title">
          <div className="section-head"><div className="section-title"><h2 id="overview-activity-title">Activiteit</h2></div></div>
          {activity.length ? <ol className="activity-list">{activity.slice(0, ACTIVITY_VISIBLE).map((item) => <li key={item.id}><button type="button" onClick={() => openHash(`#/projects/${encodeURIComponent(item.projectKey)}`)}><time dateTime={item.at} title={formatDateTime(item.at)}>{formatRelative(item.at, now)}</time><span>{item.text}</span></button></li>)}</ol>
            : <div className="forge-empty"><Clock3 size={16} aria-hidden="true" /><div><strong>Nog geen activiteit</strong></div></div>}
        </section>
      </div> : null}
    </div>
    {wizardOpen ? <ProjectOnboardingWizard onClose={() => setWizardOpen(false)} onCompleted={(project) => { setWizardOpen(false); window.location.hash = `#/projects/${encodeURIComponent(project.key)}`; }} /> : null}
  </>;
}

/** The overview's opening line: how much of the chain is complete, in one sentence. */
function chainStatement(connected: number, tasks: number): string {
  if (tasks === 1) return connected ? "De AI-taak is verbonden met een GPU." : "De AI-taak is nog niet verbonden met een GPU.";
  if (connected === tasks) return `Alle ${formatNumber(tasks)} AI-taken zijn verbonden met een GPU.`;
  return `${formatNumber(connected)} van de ${formatNumber(tasks)} AI-taken ${connected === 1 ? "is" : "zijn"} verbonden met een GPU.`;
}

/** The loading state in the final layout: five columns of node placeholders, no spinner. */
function ChainSkeleton() {
  const rows = [3, 4, 3, 3, 1];
  return <div className="chain-skeleton" role="status" aria-label="Keten laden">
    {rows.flatMap((count, column) => Array.from({ length: count }, (_, row) => <span key={`${column}-${row}`} style={{ left: `calc(${column} * 20% + ${column ? 4 : 0}px)`, width: "calc(20% - 16px)", top: 40 + row * 62 + (4 - count) * 31 }} aria-hidden="true" />))}
  </div>;
}
