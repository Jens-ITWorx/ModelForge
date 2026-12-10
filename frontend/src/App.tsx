import { lazy, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ArrowRight, Boxes, Command, FolderKanban, Menu, Monitor, Moon, PanelLeftClose,
  PanelLeftOpen, ServerCog, ShieldCheck, Sun, X,
} from "lucide-react";

import { AdvancedHub } from "./components/AdvancedHub";
import { CapabilityWorkspace } from "./components/CapabilityWorkspace";
import { CommandCenter } from "./components/CommandCenter";
import { CommandPalette } from "./components/CommandPalette";
import { HardwareWorkspace } from "./components/HardwareWorkspace";
import { ModelsRegistry } from "./components/ModelsRegistry";
import { ProjectFirstWorkspace } from "./components/ProjectFirstWorkspace";
import { WorkspaceLoadBoundary } from "./components/WorkspaceLoadBoundary";
import { SharedOllamaPanel } from "./components/SharedOllamaPanel";
import {
  api, clearOperatorCredential, onOperatorSessionInvalidated, operatorSessionVersion,
  setOperatorCredential, type OperatorIdentity, type PublicHealth, type PublicRelease,
} from "./lib/api";
import { useVisiblePolling } from "./lib/useVisiblePolling";
import { environmentLabel } from "./lib/user-language";
import { buildStamp } from "virtual:modelforge-build-provenance";
import { navigation, navigationGroups, type RouteKey } from "./navigation";
import { BuildIdentitySummary } from "./components/BuildIdentitySummary";
import type {
  CapabilityDeployment, HardwareState, ModelSummary, ProjectIntegration, ProjectSummary,
  SchedulerBudget, SystemMetadata,
} from "./types";

type Theme = "dark" | "light" | "system";

const DiscoverWorkspace = lazy(() => import("./components/DiscoverWorkspace").then((module) => ({ default: module.DiscoverWorkspace })));
const RuntimeWorkspace = lazy(() => import("./components/RuntimeWorkspace").then((module) => ({ default: module.RuntimeWorkspace })));
const LabWorkspace = lazy(() => import("./components/LabWorkspace").then((module) => ({ default: module.LabWorkspace })));
const EvaluationWorkspace = lazy(() => import("./components/EvaluationWorkspace").then((module) => ({ default: module.EvaluationWorkspace })));
const AdvisorWorkspace = lazy(() => import("./components/AdvisorWorkspace").then((module) => ({ default: module.AdvisorWorkspace })));
const LifecycleWorkspace = lazy(() => import("./components/LifecycleWorkspace").then((module) => ({ default: module.LifecycleWorkspace })));
const MigrationWorkspace = lazy(() => import("./components/MigrationWorkspace").then((module) => ({ default: module.MigrationWorkspace })));
const OperationsWorkspace = lazy(() => import("./components/OperationsWorkspace").then((module) => ({ default: module.OperationsWorkspace })));
const RecoveryWorkspace = lazy(() => import("./components/RecoveryWorkspace").then((module) => ({ default: module.RecoveryWorkspace })));
const ConfigurationWorkspace = lazy(() => import("./components/ConfigurationWorkspace").then((module) => ({ default: module.ConfigurationWorkspace })));
const PortfolioWorkspace = lazy(() => import("./components/PortfolioWorkspace").then((module) => ({ default: module.PortfolioWorkspace })));

const THEME_STORAGE_KEY = "modelforge.theme";
const SIDEBAR_STORAGE_KEY = "modelforge.sidebar-collapsed";

function readStoredTheme(): Theme {
  try {
    const value = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (value === "dark" || value === "light" || value === "system") return value;
  } catch { /* cosmetic preference only */ }
  return "system";
}

function readSidebarCollapsed(): boolean {
  try { return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "true"; }
  catch { return false; }
}

function readRoute(): string {
  const value = window.location.hash.replace(/^#\/?/, "").trim();
  return value || "overview";
}

function pathOnly(route: string): string { return route.split("?", 1)[0]; }

function routeKey(route: string): RouteKey {
  const path = pathOnly(route);
  if (path.startsWith("projects/") || path.startsWith("changes/")) return "projects";
  if (path.startsWith("models/")) return "models";
  if (path === "updates" || path.startsWith("updates/")) return "discover";
  if (path.startsWith("nodes/")) return "nodes";
  if (path.startsWith("advanced/")) {
    const candidate = path.split("/")[1] as RouteKey;
    if (navigation.some((item) => item.key === candidate)) return candidate;
    return "advanced";
  }
  const candidate = path as RouteKey;
  return navigation.some((item) => item.key === candidate) ? candidate : "overview";
}

function query(route: string): URLSearchParams {
  const marker = route.indexOf("?");
  return new URLSearchParams(marker >= 0 ? route.slice(marker + 1) : "");
}

function routeProjectKey(route: string): string | null {
  const path = pathOnly(route);
  if (path.startsWith("projects/")) return decodeURIComponent(path.split("/")[1] ?? "") || null;
  return query(route).get("project");
}

function routeChangeId(route: string): string | null {
  const path = pathOnly(route);
  if (path.startsWith("changes/")) return decodeURIComponent(path.split("/")[1] ?? "") || null;
  return query(route).get("change");
}

function routeNodeId(route: string): string | null {
  const path = pathOnly(route);
  if (path.startsWith("nodes/")) return decodeURIComponent(path.split("/")[1] ?? "") || null;
  return query(route).get("node");
}

function LoadingState() {
  return <div className="state-card" role="status" aria-live="polite" aria-atomic="true"><span className="state-spinner" aria-hidden="true" />ModelForge laden…</div>;
}

export default function App() {
  const [route, setRoute] = useState(readRoute);
  const [models, setModels] = useState<ModelSummary[]>([]);
  const [modelTotal, setModelTotal] = useState<number | null>(null);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [projectIntegrations, setProjectIntegrations] = useState<ProjectIntegration[]>([]);
  const [hardware, setHardware] = useState<HardwareState | null>(null);
  const [deployments, setDeployments] = useState<CapabilityDeployment[]>([]);
  const [budgets, setBudgets] = useState<SchedulerBudget[]>([]);
  const [deploymentsLoaded, setDeploymentsLoaded] = useState(false);
  const [budgetsLoaded, setBudgetsLoaded] = useState(false);
  const [system, setSystem] = useState<SystemMetadata | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [operatorUnlocked, setOperatorUnlocked] = useState(false);
  const [operatorIdentity, setOperatorIdentity] = useState<OperatorIdentity | null>(null);
  const [consoleLocksAt, setConsoleLocksAt] = useState<number | null>(null);
  const [operatorDraft, setOperatorDraft] = useState("");
  const [unlocking, setUnlocking] = useState(false);
  const [keyRecovery, setKeyRecovery] = useState(false);
  const [publicHealth, setPublicHealth] = useState<PublicHealth | null>();
  const [publicRelease, setPublicRelease] = useState<PublicRelease | null>(null);
  const [theme, setTheme] = useState<Theme>(readStoredTheme);
  const [navOpen, setNavOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(readSidebarCollapsed);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const liveRefreshVersion = useRef<number | null>(null);
  const menuTrigger = useRef<HTMLButtonElement>(null);
  const menuClose = useRef<HTMLButtonElement>(null);
  const loginGeneration = useRef(0);
  const loginBusy = useRef(false);

  const activeRoute = routeKey(route);
  const routeInfo = useMemo(() => navigation.find((item) => item.key === activeRoute) ?? navigation[0], [activeRoute]);
  const activeNavigationKey = routeInfo.advanced ? "advanced" : activeRoute;
  const activeNavigationCurrent = routeInfo.advanced && activeRoute !== "advanced" ? "location" : "page";
  const selectedProjectKey = routeProjectKey(route);
  const selectedChangeId = routeChangeId(route);
  const selectedNodeId = routeNodeId(route);
  const selectedDeploymentId = query(route).get("deployment");
  const selectedBackupId = query(route).get("backup");
  const selectedAlertId = query(route).get("alert");
  const selectedMigrationPlanId = query(route).get("migration");

  const loadPlatform = useCallback(async () => {
    const version = operatorSessionVersion();
    setLoading(true); setError(null);
    try {
      const [systemData, modelData, projectData, integrationData, hardwareData] = await Promise.all([
        api.system(), api.models(), api.projects(), api.projectIntegrations(), api.hardware(),
      ]);
      if (version !== operatorSessionVersion()) return;
      setSystem(systemData); setModels(modelData.items); setModelTotal(modelData.total); setProjects(projectData); setProjectIntegrations(integrationData); setHardware(hardwareData);
      const [deploymentResult, budgetResult] = await Promise.allSettled([api.capabilityDeployments(), api.scheduler()]);
      if (version !== operatorSessionVersion()) return;
      setDeploymentsLoaded(deploymentResult.status === "fulfilled");
      setBudgetsLoaded(budgetResult.status === "fulfilled");
      if (deploymentResult.status === "fulfilled") setDeployments(deploymentResult.value);
      if (budgetResult.status === "fulfilled") setBudgets(budgetResult.value);
      setLastUpdated(new Date());
    } catch (cause) {
      if (version === operatorSessionVersion()) setError(cause instanceof Error ? cause.message : "ModelForge kon niet worden geladen.");
    } finally { if (version === operatorSessionVersion()) setLoading(false); }
  }, []);

  const navigate = useCallback((key: string, deepLink?: string) => {
    const target = deepLink ?? `#/${key}`;
    window.location.hash = target.startsWith("#") ? target.slice(1) : target;
    setRoute(readRoute());
    setNavOpen(false);
    setPaletteOpen(false);
  }, []);

  function lockOperatorSession() {
    loginGeneration.current += 1; loginBusy.current = false; clearOperatorCredential();
    setOperatorDraft(""); setOperatorUnlocked(false); setOperatorIdentity(null); setConsoleLocksAt(null);
    setLoading(false); setRefreshing(false); setNavOpen(false); setPaletteOpen(false);
    setModels([]); setModelTotal(null); setProjects([]); setProjectIntegrations([]); setHardware(null); setDeployments([]); setBudgets([]);
    setDeploymentsLoaded(false); setBudgetsLoaded(false); setSystem(null); setError(null); setPollError(null); setLastUpdated(null);
  }

  useEffect(() => () => { loginGeneration.current += 1; clearOperatorCredential(); }, []);
  useEffect(() => {
    const handle = () => setRoute(readRoute());
    window.addEventListener("hashchange", handle);
    let active = true;
    void api.liveness().then((health) => { if (active) setPublicHealth(health); }, () => { if (active) setPublicHealth(null); });
    void api.version().then((release) => { if (active) setPublicRelease(release); }, () => {});

    return () => { active = false; window.removeEventListener("hashchange", handle); };
  }, []);
  useEffect(() => { if (operatorUnlocked) void loadPlatform(); }, [operatorUnlocked, loadPlatform]);
  useEffect(() => onOperatorSessionInvalidated(() => { lockOperatorSession(); setError("Je sessie is verlopen. Meld opnieuw aan om verder te gaan."); }), []);
  useVisiblePolling(() => { void refreshDashboard(); }, 10_000, operatorUnlocked && (activeRoute === "overview" || activeRoute === "nodes"));
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme"); else root.setAttribute("data-theme", theme);
    try { window.localStorage.setItem(THEME_STORAGE_KEY, theme); } catch { /* not load-bearing */ }
  }, [theme]);
  useEffect(() => {
    try { window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(sidebarCollapsed)); } catch { /* visual preference only */ }
  }, [sidebarCollapsed]);
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setNavOpen(false); setPaletteOpen(false); }
      if (operatorUnlocked && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k" && !document.querySelector('[aria-modal="true"]')) { event.preventDefault(); setPaletteOpen((value) => !value); }
    };
    window.addEventListener("keydown", handler); return () => window.removeEventListener("keydown", handler);
  }, [operatorUnlocked]);
  useEffect(() => {
    if (!navOpen) return;
    menuClose.current?.focus();
    const desktop = window.matchMedia?.("(min-width: 861px)");
    const closeOnDesktop = () => { if (desktop?.matches) setNavOpen(false); };
    desktop?.addEventListener("change", closeOnDesktop);
    return () => {
      desktop?.removeEventListener("change", closeOnDesktop);
      menuTrigger.current?.focus();
    };
  }, [navOpen]);

  async function refreshDashboard() {
    const version = operatorSessionVersion();
    if (liveRefreshVersion.current === version) return;
    liveRefreshVersion.current = version;
    setRefreshing(true);
    try {
      const [hardwareResult, deploymentResult, budgetResult] = await Promise.allSettled([api.hardware(), api.capabilityDeployments(), api.scheduler()]);
      if (version !== operatorSessionVersion()) return;
      if (hardwareResult.status === "fulfilled") { setHardware(hardwareResult.value); setLastUpdated(new Date()); }
      setDeploymentsLoaded(deploymentResult.status === "fulfilled"); setBudgetsLoaded(budgetResult.status === "fulfilled");
      if (deploymentResult.status === "fulfilled") setDeployments(deploymentResult.value);
      if (budgetResult.status === "fulfilled") setBudgets(budgetResult.value);
      const failures = [hardwareResult, deploymentResult, budgetResult].filter((item) => item.status === "rejected").length;
      setPollError(failures ? `${failures} bron${failures === 1 ? "" : "nen"} voor live status zijn tijdelijk niet beschikbaar.` : null);
    } finally {
      if (liveRefreshVersion.current === version) liveRefreshVersion.current = null;
      if (version === operatorSessionVersion()) setRefreshing(false);
    }
  }

  function cycleTheme() { setTheme((value) => value === "system" ? "dark" : value === "dark" ? "light" : "system"); }

  async function unlockOperatorSession(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!operatorDraft || loginBusy.current) return;
    loginBusy.current = true;
    const generation = ++loginGeneration.current;
    const submitted = operatorDraft;
    setOperatorDraft(""); setUnlocking(true); setError(null);
    const started = Date.now();
    try {
      const session = keyRecovery ? null : await api.loginWithPassword(submitted);
      if (generation !== loginGeneration.current) return;
      const credential = session?.access_token ?? submitted;
      const identity = await api.verifyOperatorCredential(credential);
      if (generation !== loginGeneration.current) return;
      const serverTime = Date.parse(identity.server_time);
      const keyExpiry = identity.credential_expires_at ? Date.parse(identity.credential_expires_at) : Infinity;
      const duration = Math.min(identity.console_lock_after_seconds * 1000, keyExpiry - serverTime, 900_000);
      if (!identity.subject || !["viewer", "operator", "admin"].includes(identity.role) || !Number.isFinite(serverTime) || !Number.isFinite(duration) || duration <= 0) throw new Error("ModelForge gaf geen geldige sessie terug.");
      const deadline = Math.min(started + duration, session ? Date.parse(session.expires_at) : Infinity);
      if (deadline <= Date.now()) throw new Error("De toegang is verlopen tijdens de controle.");
      setOperatorCredential(credential, deadline); setOperatorIdentity(identity); setConsoleLocksAt(deadline); setOperatorUnlocked(true);
    } catch (cause) {
      if (generation !== loginGeneration.current) return;
      clearOperatorCredential(); setError(cause instanceof Error ? cause.message : "Aanmelden is mislukt.");
    } finally { if (generation === loginGeneration.current) { loginBusy.current = false; setUnlocking(false); } }
  }

  if (!operatorUnlocked) return <OperatorSessionLock keyRecovery={keyRecovery} credential={operatorDraft} unlocking={unlocking} error={error} health={publicHealth} theme={theme} onRecovery={() => { lockOperatorSession(); setKeyRecovery((value) => !value); }} onCredential={setOperatorDraft} onSubmit={unlockOperatorSession} onTheme={cycleTheme} />;

  return <div className={sidebarCollapsed ? "shell sidebar-collapsed" : "shell"}>
    <a className="skip-link" href="#workspace-content" onClick={(event) => { event.preventDefault(); document.getElementById("workspace-content")?.focus(); }}>Naar inhoud</a>
    <div className="mobile-bar" inert={navOpen || paletteOpen ? true : undefined}><button ref={menuTrigger} aria-controls="primary-sidebar" onClick={() => setNavOpen(true)} aria-label="Navigatie openen" aria-expanded={navOpen}><Menu size={17} /></button><strong>{routeInfo.label}</strong><ThemeButton theme={theme} onClick={cycleTheme} /></div>
    {navOpen ? <div className="nav-scrim" aria-hidden="true" onClick={() => setNavOpen(false)} /> : null}
    <aside id="primary-sidebar" className={navOpen ? "sidebar open" : "sidebar"} aria-label="Hoofdnavigatie" role={navOpen ? "dialog" : undefined} aria-modal={navOpen || undefined}
      onKeyDown={(event) => {
        if (!navOpen || event.key !== "Tab") return;
        const routes = event.currentTarget.querySelectorAll<HTMLButtonElement>("nav button");
        const last = routes[routes.length - 1];
        if (event.shiftKey && document.activeElement === menuClose.current) { event.preventDefault(); last?.focus(); }
        if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); menuClose.current?.focus(); }
      }}>
      <div className="brand"><div className="brand-mark"><Boxes size={18} /></div><div className="brand-copy"><strong>ModelForge</strong><span>Modelbeheer</span></div><button className="sidebar-collapse" onClick={() => setSidebarCollapsed((value) => !value)} aria-label={sidebarCollapsed ? "Navigatie uitklappen" : "Navigatie inklappen"} title={sidebarCollapsed ? "Navigatie uitklappen" : "Navigatie inklappen"}>{sidebarCollapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}</button>{navOpen ? <button ref={menuClose} className="theme-toggle sidebar-close" onClick={() => setNavOpen(false)} aria-label="Navigatie sluiten"><X size={15} /></button> : null}</div>
      <div className="nav-groups">{navigationGroups.map((group) => <div className="nav-group" key={group}><nav aria-label={group}>{navigation.filter((item) => item.group === group).map((item) => <button key={item.key} className={activeNavigationKey === item.key ? "active" : ""} onClick={() => navigate(item.key)} aria-current={activeNavigationKey === item.key ? activeNavigationCurrent : undefined} aria-label={sidebarCollapsed ? item.label : undefined} title={sidebarCollapsed ? item.label : undefined}><item.icon size={16} /><span className="nav-copy"><strong>{item.label}</strong><small>{item.shortDescription}</small></span></button>)}</nav></div>)}</div>
      <div className="sidebar-footer"><span className={`status-dot ${error || pollError ? "error" : system ? "" : "pending"}`} /><span>{error || pollError ? "Aandacht nodig" : `ModelForge ${system?.version ?? "…"}`}</span></div>
    </aside>

    <main id="workspace-content" tabIndex={-1} inert={navOpen || paletteOpen ? true : undefined}>
      <div className="workspace-toolbar" role="toolbar" aria-label="Werkbalk"><div className="breadcrumbs"><strong>{routeInfo.label}</strong></div><div className="workspace-actions"><button className="quick-jump" aria-label="Zoeken" onClick={() => setPaletteOpen(true)}><Command size={14} /><span>Zoeken</span><kbd>Ctrl K</kbd></button><button className="session-lock" aria-label="Vergrendelen" onClick={lockOperatorSession}><ShieldCheck size={14} /><span>Vergrendelen</span></button><ThemeButton theme={theme} onClick={cycleTheme} /></div></div>
      <header className="page-header"><div><h1>{routeInfo.label}</h1><p>{routeInfo.description}</p></div><div className="page-identity"><span className="foundation-badge"><span className={`status-dot ${error || pollError ? "error" : system ? "" : "pending"}`} />{environmentLabel(system?.environment)} · v{system?.version ?? "…"}</span><BuildIdentitySummary web={buildStamp} api={publicRelease} /></div></header>

      {operatorIdentity ? <details className="operator-session-summary"><summary>Sessie & rechten</summary><span><strong>{operatorIdentity.subject}</strong> · {operatorIdentity.role}</span><span>Vergrendelt om {consoleLocksAt ? new Date(consoleLocksAt).toLocaleTimeString() : "onbekend"}</span>{operatorIdentity.credential_expires_at ? <span>Toegang geldig tot {new Date(operatorIdentity.credential_expires_at).toLocaleString()}</span> : null}</details> : null}
      {error ? <div className="error-banner" role="alert"><strong>ModelForge kon deze actie niet voltooien</strong><span>{error}</span><button onClick={() => void loadPlatform()}>Opnieuw proberen</button></div> : null}
      {pollError ? <div className="error-banner" role="status"><strong>Live status mogelijk verouderd</strong><span>{pollError} De laatst bekende gegevens blijven zichtbaar.</span></div> : null}
      {loading ? <LoadingState /> : null}

      <WorkspaceLoadBoundary key={`${route}:${operatorSessionVersion()}`} workspaceName={routeInfo.label}>
        {!loading && system && activeRoute === "overview" ? <CommandCenter canCreateProject={operatorIdentity?.role === "admin" || operatorIdentity?.role === "operator"} modelTotal={modelTotal} system={system} models={models} projects={projects} integrations={projectIntegrations} hardware={hardware} deployments={deployments} budgets={budgets} deploymentsLoaded={deploymentsLoaded} budgetsLoaded={budgetsLoaded} pollError={pollError} lastUpdated={lastUpdated} refreshing={refreshing} onRefresh={refreshDashboard} onNavigate={(key, path) => navigate(key, path)} /> : null}
        {!loading && activeRoute === "projects" ? <ProjectFirstWorkspace role={operatorIdentity?.role ?? "viewer"} selectedProjectKey={selectedProjectKey} selectedChangeId={selectedChangeId} onNavigate={navigate} /> : null}
        {!loading && activeRoute === "models" ? <><ModelsRegistry /><SharedOllamaPanel /></> : null}
        {!loading && activeRoute === "discover" ? <DiscoverWorkspace /> : null}
        {!loading && activeRoute === "advanced" ? <AdvancedHub onNavigate={(key) => navigate(key, `#/advanced/${key}`)} /> : null}
        {!loading && activeRoute === "nodes" ? <HardwareWorkspace hardware={hardware} role={operatorIdentity?.role ?? "viewer"} supportedProtocolVersions={publicRelease?.compatibility?.supported_agent_protocol_versions ?? []} targetNodeId={selectedNodeId} onNavigate={navigate} onChanged={setHardware} onError={setError} /> : null}
        {!loading && activeRoute === "runtime" ? <RuntimeWorkspace role={operatorIdentity?.role ?? "viewer"} /> : null}
        {!loading && activeRoute === "lab" ? <LabWorkspace role={operatorIdentity?.role ?? "viewer"} /> : null}
        {!loading && activeRoute === "capabilities" ? <CapabilityWorkspace role={operatorIdentity?.role ?? "viewer"} targetDeploymentId={selectedDeploymentId} onError={setError} /> : null}
        {!loading && activeRoute === "evaluation" ? <EvaluationWorkspace /> : null}
        {!loading && activeRoute === "recommendations" ? <AdvisorWorkspace /> : null}
        {!loading && activeRoute === "lifecycle" ? <LifecycleWorkspace /> : null}
        {!loading && activeRoute === "migrations" ? <MigrationWorkspace targetPlanId={selectedMigrationPlanId} /> : null}
        {!loading && activeRoute === "operations" ? <OperationsWorkspace role={operatorIdentity?.role ?? "viewer"} targetAlertId={selectedAlertId} /> : null}
        {!loading && activeRoute === "portfolio" ? <PortfolioWorkspace /> : null}
        {!loading && activeRoute === "configuration" ? <ConfigurationWorkspace role={operatorIdentity?.role ?? "viewer"} currentSubject={operatorIdentity?.subject} /> : null}
        {!loading && activeRoute === "recovery" ? <RecoveryWorkspace targetBackupId={selectedBackupId} /> : null}
      </WorkspaceLoadBoundary>
    </main>
    <CommandPalette open={paletteOpen} navigation={navigation} models={models} nodes={hardware?.nodes ?? []} deployments={deployments} canSearchAdminEntities={operatorIdentity?.role === "admin"} onClose={() => setPaletteOpen(false)} onNavigate={(key, deepLink) => navigate(key, deepLink ?? (navigation.find((item) => item.key === key)?.advanced ? `#/advanced/${key}` : undefined))} />
  </div>;
}

type EntryStage = "projects" | "models" | "runtime";

const entryStages: ReadonlyArray<{
  key: EntryStage;
  label: string;
  copy: string;
  icon: typeof FolderKanban;
}> = [
  {
    key: "projects",
    label: "Projecten",
    copy: "Breng elke AI-taak samen met het project dat erop vertrouwt.",
    icon: FolderKanban,
  },
  {
    key: "models",
    label: "Modellen",
    copy: "Vergelijk een kandidaat met de stabiele, traceerbare identiteit.",
    icon: Boxes,
  },
  {
    key: "runtime",
    label: "Runtime",
    copy: "Zie waar capaciteit beschikbaar is en verifieer echte projectrequests.",
    icon: ServerCog,
  },
];

function OperatorSessionLock({ keyRecovery, onRecovery, credential, unlocking, error, health, theme, onCredential, onSubmit, onTheme }: {
  keyRecovery: boolean; onRecovery: () => void; credential: string; unlocking: boolean; error: string | null;
  health: PublicHealth | null | undefined; theme: Theme; onCredential: (value: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void; onTheme: () => void;
}) {
  const [activeStage, setActiveStage] = useState<EntryStage>("projects");
  const active = entryStages.find((stage) => stage.key === activeStage) ?? entryStages[0]!;
  const availability = health?.status === "healthy" ? "Control plane bereikbaar"
    : health ? "Control plane reageert" : health === null ? "Control plane niet bereikbaar" : "Verbinding controleren…";

  return <main className="operator-entry-shell">
    <div className="operator-entry-brand"><div className="brand-mark"><Boxes size={20} /></div><span>ModelForge</span><ThemeButton theme={theme} onClick={onTheme} /></div>
    <section className="operator-signin-panel" aria-labelledby="operator-lock-title">
      <div className="operator-signin-heading"><h1 id="operator-lock-title">Aanmelden</h1><p>Open je lokale ModelForge-console.</p></div>
      <form onSubmit={onSubmit}>
        <label htmlFor="operator-session-key">{keyRecovery ? "Operator API-key" : "Wachtwoord"}</label>
        <input id="operator-session-key" name={keyRecovery ? "operator-api-key" : "password"} type="password" autoComplete={keyRecovery ? "off" : "current-password"} value={credential} onChange={(event) => onCredential(event.target.value)} autoFocus />
        <button className="primary-action" type="submit" disabled={!credential || unlocking}>{unlocking ? "Controleren…" : "Aanmelden"}<ArrowRight size={16} aria-hidden="true" /></button>
      </form>
      <button className="operator-alternate-login" type="button" onClick={onRecovery}>{keyRecovery ? "Inloggen met wachtwoord" : "Inloggen met API-key"}</button>
      {error ? <div className="error-banner" role="alert"><strong>Aanmelden mislukt</strong><span>{error}</span></div> : null}
      <p className="operator-session-note"><ShieldCheck aria-hidden="true" size={16} />Je toegangsgegevens blijven alleen in dit browservenster.</p>
      <span role="status" className="operator-availability"><span className={`status-dot ${health?.status === "healthy" ? "" : health === null ? "error" : "pending"}`} />{availability}</span>
    </section>
    <section className="operator-entry-story" aria-labelledby="project-flow-heading">
      <div className="operator-entry-copy"><h2 id="project-flow-heading">Van project<br />naar <em>runtime.</em></h2><p>Volg de AI-taak van een project tot het model dat de aanvraag uitvoert.</p></div>
      <section className="project-flow-illustration" aria-label="Hoe ModelForge projecten met modellen en runtime verbindt">
        <div className="project-flow-controls" role="group" aria-label="Bekijk een stap in de projectflow">
          {entryStages.map((stage) => {
            const Icon = stage.icon;
            const isActive = stage.key === activeStage;
            return <button type="button" key={stage.key} className={isActive ? "active" : ""} aria-pressed={isActive} onClick={() => setActiveStage(stage.key)}>
              <span className="project-flow-icon"><Icon size={18} /></span><span><strong>{stage.label}</strong><small>{stage.key === "projects" ? "werk en AI-taken" : stage.key === "models" ? "huidig en kandidaat" : "capaciteit en bewijs"}</small></span>{stage.key !== "runtime" ? <ArrowRight className="project-flow-arrow" size={16} aria-hidden="true" /> : null}
            </button>;
          })}
        </div>
        <div className="project-flow-caption" aria-live="polite"><strong>{active.label}</strong><p>{active.copy}</p></div>
      </section>
    </section>
  </main>;
}

function ThemeButton({ theme, onClick }: { theme: Theme; onClick: () => void }) {
  const Icon = theme === "dark" ? Moon : theme === "light" ? Sun : Monitor;
  const next = theme === "system" ? "donker" : theme === "dark" ? "licht" : "systeem";
  return <button className="theme-toggle" onClick={onClick} title={`Thema: ${theme}. Wissel naar ${next}.`} aria-label={`Thema wisselen naar ${next}`}><Icon size={15} /></button>;
}
