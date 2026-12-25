import { lazy, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { flushSync } from "react-dom";
import { Tick, motionAllowed } from "./lib/motion";
import {
  ArrowRight, Contrast, Menu, Monitor, Moon, Pause, Play, Search, ShieldCheck, Sun, X,
} from "lucide-react";

import { AdvancedHub } from "./components/AdvancedHub";
import { BrandMark } from "./components/BrandMark";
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
import { environmentLabel, userErrorMessage } from "./lib/user-language";
import { formatDateTime, formatGiB, formatTime } from "./lib/format";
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
const MOTION_STORAGE_KEY = "modelforge.motion";
const CONTRAST_STORAGE_KEY = "modelforge.contrast";
/** Hardware and routes poll every 10 s; three missed polls make the strip say so. */
const STALE_AFTER_MS = 30_000;

type SystemState = "rust" | "druk" | "storing" | "onbekend";

function readFlag(key: string, fallback: boolean): boolean {
  try {
    const value = window.localStorage.getItem(key);
    return value === null ? fallback : value === "true";
  } catch { return fallback; }
}

function prefersReducedMotion(): boolean {
  try { return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false; }
  catch { return false; }
}

function readStoredTheme(): Theme {
  try {
    const value = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (value === "dark" || value === "light" || value === "system") return value;
  } catch { /* cosmetic preference only */ }
  return "dark";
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
  const routeRef = useRef(route);
  // Page changes cross-fade the content while the strip and sidebar stay put (View Transitions).
  const applyRoute = useCallback(() => {
    const next = readRoute();
    if (next === routeRef.current) return;
    routeRef.current = next;
    const doc = document as Document & { startViewTransition?: (update: () => void) => unknown };
    if (doc.startViewTransition && motionAllowed()) doc.startViewTransition(() => flushSync(() => setRoute(next)));
    else setRoute(next);
  }, []);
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
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [motion, setMotion] = useState(() => readFlag(MOTION_STORAGE_KEY, !prefersReducedMotion()));
  const [highContrast, setHighContrast] = useState(() => readFlag(CONTRAST_STORAGE_KEY, false));
  const [stale, setStale] = useState(false);
  const [summaryError, setSummaryError] = useState<string | null>(null);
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
      if (version === operatorSessionVersion()) setError(userErrorMessage(cause, "ModelForge kon niet worden geladen."));
    } finally { if (version === operatorSessionVersion()) setLoading(false); }
  }, []);

  const navigate = useCallback((key: string, deepLink?: string) => {
    const target = deepLink ?? `#/${key}`;
    window.location.hash = target.startsWith("#") ? target.slice(1) : target;
    applyRoute();
    setNavOpen(false);
    setPaletteOpen(false);
  }, [applyRoute]);

  function lockOperatorSession() {
    loginGeneration.current += 1; loginBusy.current = false; clearOperatorCredential();
    setOperatorDraft(""); setOperatorUnlocked(false); setOperatorIdentity(null); setConsoleLocksAt(null);
    setLoading(false); setRefreshing(false); setNavOpen(false); setPaletteOpen(false);
    setModels([]); setModelTotal(null); setProjects([]); setProjectIntegrations([]); setHardware(null); setDeployments([]); setBudgets([]);
    setDeploymentsLoaded(false); setBudgetsLoaded(false); setSystem(null); setError(null); setPollError(null); setLastUpdated(null);
  }

  useEffect(() => () => { loginGeneration.current += 1; clearOperatorCredential(); }, []);
  useEffect(() => {
    const handle = () => applyRoute();
    window.addEventListener("hashchange", handle);
    let active = true;
    void api.liveness().then((health) => { if (active) setPublicHealth(health); }, () => { if (active) setPublicHealth(null); });
    void api.version().then((release) => { if (active) setPublicRelease(release); }, () => {});

    return () => { active = false; window.removeEventListener("hashchange", handle); };
  }, [applyRoute]);
  useEffect(() => { if (operatorUnlocked) void loadPlatform(); }, [operatorUnlocked, loadPlatform]);
  useEffect(() => onOperatorSessionInvalidated(() => { lockOperatorSession(); setError("Je sessie is verlopen. Meld opnieuw aan om verder te gaan."); }), []);
  // The status strip is on every page, so its sources keep polling everywhere: fast where the
  // live chain is shown, slower elsewhere, but always inside the stale threshold.
  useVisiblePolling(() => { void refreshDashboard(); }, activeRoute === "overview" || activeRoute === "nodes" ? 10_000 : 20_000, operatorUnlocked);
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme"); else root.setAttribute("data-theme", theme);
    try { window.localStorage.setItem(THEME_STORAGE_KEY, theme); } catch { /* not load-bearing */ }
  }, [theme]);
  useEffect(() => {
    document.documentElement.setAttribute("data-motion", motion ? "on" : "off");
    try { window.localStorage.setItem(MOTION_STORAGE_KEY, String(motion)); } catch { /* visual preference only */ }
  }, [motion]);
  useEffect(() => {
    if (highContrast) document.documentElement.setAttribute("data-contrast", "high"); else document.documentElement.removeAttribute("data-contrast");
    try { window.localStorage.setItem(CONTRAST_STORAGE_KEY, String(highContrast)); } catch { /* visual preference only */ }
  }, [highContrast]);
  // Staleness flips once, 30 s after the last successful refresh, instead of a clock re-rendering the console.
  useEffect(() => {
    setStale(false);
    if (!lastUpdated) return;
    const remaining = lastUpdated.getTime() + STALE_AFTER_MS - Date.now();
    if (remaining <= 0) { setStale(true); return; }
    const timer = window.setTimeout(() => setStale(true), remaining);
    return () => window.clearTimeout(timer);
  }, [lastUpdated]);
  // After unlocking, focus starts at the page title rather than on the document body.
  useEffect(() => {
    if (operatorUnlocked) window.requestAnimationFrame(() => {
      document.querySelector<HTMLElement>(".page-head h1")?.focus({ preventScroll: true });
    });
  }, [operatorUnlocked]);
  // Every screen opens at its own top, not at the scroll position of the previous one.
  useEffect(() => { document.documentElement.scrollTop = 0; }, [activeRoute]);
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        const session = document.querySelector<HTMLDetailsElement>(".strip-session[open]");
        // The session panel is the innermost layer when open: Escape closes only it.
        if (session) { session.open = false; session.querySelector("summary")?.focus(); event.preventDefault(); return; }
        setNavOpen(false); setPaletteOpen(false);
      }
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
      const failed = ([[hardwareResult, "hardware"], [deploymentResult, "routes"], [budgetResult, "GPU-budget"]] as const).filter(([result]) => result.status === "rejected").map(([, name]) => name);
      setPollError(failed.length ? `Niet bereikbaar: ${failed.join(", ")}.` : null);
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
      clearOperatorCredential();
      const status = (cause as { status?: unknown } | null)?.status;
      setError(status === 401 || status === 403 ? "Wachtwoord of API-key wordt niet aanvaard." : userErrorMessage(cause, "Aanmelden is mislukt."));
    } finally { if (generation === loginGeneration.current) { loginBusy.current = false; setUnlocking(false); } }
  }

  if (!operatorUnlocked) return <OperatorSessionLock keyRecovery={keyRecovery} credential={operatorDraft} unlocking={unlocking} error={error} health={publicHealth} theme={theme} onRecovery={() => { lockOperatorSession(); setKeyRecovery((value) => !value); }} onCredential={setOperatorDraft} onSubmit={unlockOperatorSession} onTheme={cycleTheme} />;

  // Last known budgets stay visible through a failed poll; the strip then marks them as stale.
  const pressure = budgets.length ? budgets.reduce((current, budget) => {
    const rank = { NORMAL: 0, ELEVATED: 1, HIGH: 2, CRITICAL: 3 } as const;
    return rank[budget.pressure_state] > rank[current.pressure_state] ? budget : current;
  }) : null;
  const freeVram = budgets.length ? budgets.reduce((total, budget) => total + Math.max(0, budget.schedulable_free_vram_bytes), 0) : null;
  const systemState: SystemState = error || pollError || summaryError || pressure?.pressure_state === "CRITICAL" ? "storing"
    : !system || stale ? "onbekend"
    : pressure && pressure.pressure_state !== "NORMAL" ? "druk" : "rust";
  const systemStateLabel = { rust: "In rust", druk: "Onder druk", storing: "Storing", onbekend: stale ? "Verouderd" : "Laden" }[systemState];

  return <div className="shell" data-system={systemState}>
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
      <div className="brand"><BrandMark size={26} /><strong className="brand-name">ModelForge</strong>{navOpen ? <button ref={menuClose} className="theme-toggle sidebar-close" onClick={() => setNavOpen(false)} aria-label="Navigatie sluiten"><X size={15} /></button> : null}</div>
      <div className="nav-groups">{navigationGroups.map((group) => <div className="nav-group" key={group}><nav aria-label={group}>{navigation.filter((item) => item.group === group).map((item) => <button key={item.key} className={activeNavigationKey === item.key ? "active" : ""} onClick={() => navigate(item.key)} aria-current={activeNavigationKey === item.key ? activeNavigationCurrent : undefined} aria-label={item.label} title={item.shortDescription}><item.icon size={16} /><span className="nav-copy"><strong>{item.label}</strong></span></button>)}</nav></div>)}</div>
    </aside>

    <main id="workspace-content" tabIndex={-1} inert={navOpen || paletteOpen ? true : undefined}>
      <header className="status-strip">
        <div className="strip-signals" role="group" aria-label="Systeemstatus">
          <span className="strip-signal" title={`Bijgewerkt ${lastUpdated ? formatTime(lastUpdated) : "nog niet"}`}>
            <span className={`status-dot state-${systemState}`} aria-hidden="true" />
            <span className={`signal-label state-${systemState}`}>{systemStateLabel}</span>
            <Tick className={pressure && pressure.pressure_state !== "NORMAL" ? "signal-warn" : "signal-quiet"} value={pressure ? `${pressure.pressure_state}:${formatGiB(freeVram)}` : budgetsLoaded ? "none" : "unloaded"}>{pressure ? `GPU ${pressure.pressure_state === "NORMAL" ? "" : `${pressureLabel(pressure.pressure_state).toLowerCase()} · `}${formatGiB(freeVram)} vrij` : budgetsLoaded ? "geen GPU-budget" : "GPU niet geladen"}</Tick>
            {stale || (pollError && lastUpdated) || !lastUpdated ? <time className="signal-time signal-warn" dateTime={lastUpdated?.toISOString()}>{lastUpdated ? `stand van ${formatTime(lastUpdated)}` : "nog niet bijgewerkt"}</time> : null}
          </span>
        </div>
        <div className="workspace-actions">
          <button className="quick-jump" aria-label="Zoeken" title="Zoeken (Ctrl K)" onClick={() => setPaletteOpen(true)}><Search size={16} /></button>
          <button className="strip-toggle" aria-pressed={!motion} aria-label="Beweging pauzeren" title={motion ? "Beweging pauzeren" : "Beweging gepauzeerd: klik om te hervatten"} onClick={() => setMotion((value) => !value)}>{motion ? <Pause size={14} /> : <Play size={14} />}</button>
          {operatorIdentity ? <details className="strip-session"><summary aria-label="Sessie, weergave en vergrendelen" title={`${operatorIdentity.subject} · ${operatorIdentity.role}`}><span className="session-initial" aria-hidden="true">{operatorIdentity.subject.slice(0, 1).toUpperCase()}</span></summary><div className="strip-session-panel">
            <dl><div><dt>Aangemeld als</dt><dd>{operatorIdentity.subject}</dd></div><div><dt>Rol</dt><dd>{operatorIdentity.role}</dd></div><div><dt>Vergrendelt om</dt><dd>{consoleLocksAt ? formatTime(consoleLocksAt) : "onbekend"}</dd></div>{operatorIdentity.credential_expires_at ? <div><dt>Toegang geldig tot</dt><dd>{formatDateTime(operatorIdentity.credential_expires_at)}</dd></div> : null}<div><dt>Omgeving</dt><dd>{environmentLabel(system?.environment)} · v{system?.version ?? "…"}</dd></div></dl>
            <div className="session-display" role="group" aria-label="Weergave"><span className="micro-label">Weergave</span><ThemeButton theme={theme} onClick={cycleTheme} /><button className="strip-toggle" aria-pressed={highContrast} aria-label="Hoog contrast" title="Hoog contrast / presentatiemodus" onClick={() => setHighContrast((value) => !value)}><Contrast size={14} /><span>Contrast</span></button></div>
            <BuildIdentitySummary web={buildStamp} api={publicRelease} />
            <button className="session-lock" aria-label="Vergrendelen" onClick={lockOperatorSession}><ShieldCheck size={14} /><span>Vergrendelen</span></button>
          </div></details> : <button className="session-lock" aria-label="Vergrendelen" onClick={lockOperatorSession}><ShieldCheck size={14} /></button>}
        </div>
      </header>
      {/* The overview opens with its own statement, so its title stays for assistive technology only. */}
      <div className={activeRoute === "overview" ? "page-head visually-hidden" : "page-head"}><h1 title={routeInfo.description} tabIndex={-1}>{routeInfo.label}</h1></div>

      {error ? <div className="error-banner" role="alert"><strong>ModelForge kon deze actie niet voltooien</strong><span>{error}</span><button onClick={() => void loadPlatform()}>Opnieuw proberen</button></div> : null}
      {pollError ? <div className="error-banner warn" role="status"><strong>Live status mogelijk verouderd</strong><span>{pollError} De laatst bekende gegevens blijven zichtbaar.</span></div> : null}
      {loading ? <LoadingState /> : null}

      <WorkspaceLoadBoundary key={`${route}:${operatorSessionVersion()}`} workspaceName={routeInfo.label}>
        {!loading && system && activeRoute === "overview" ? <CommandCenter canCreateProject={operatorIdentity?.role === "admin" || operatorIdentity?.role === "operator"} modelTotal={modelTotal} models={models} hardware={hardware} deployments={deployments} budgets={budgets} deploymentsLoaded={deploymentsLoaded} budgetsLoaded={budgetsLoaded} lastUpdated={lastUpdated} refreshing={refreshing} onRefresh={refreshDashboard} onNavigate={(key, path) => navigate(key, path)} onSummaryError={setSummaryError} /> : null}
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

function OperatorSessionLock({ keyRecovery, onRecovery, credential, unlocking, error, health, theme, onCredential, onSubmit, onTheme }: {
  keyRecovery: boolean; onRecovery: () => void; credential: string; unlocking: boolean; error: string | null;
  health: PublicHealth | null | undefined; theme: Theme; onCredential: (value: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void; onTheme: () => void;
}) {
  // The liveness endpoint answers "ok"; "healthy" is the vocabulary of the readiness endpoint.
  const serverLive = health?.status === "ok";
  const availability = serverLive ? "ModelForge-server bereikbaar"
    : health ? "ModelForge-server reageert" : health === null ? "ModelForge-server niet bereikbaar" : "Verbinding controleren…";

  return <main className="operator-entry-shell">
    <div className="operator-entry-brand"><BrandMark size={30} /><strong className="brand-name">ModelForge</strong><ThemeButton theme={theme} onClick={onTheme} /></div>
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
      <span role="status" className="operator-availability"><span className={`status-dot ${serverLive ? "" : health === null ? "error" : "pending"}`} />{availability}</span>
    </section>
    <section className="operator-entry-story" aria-labelledby="entry-story-heading">
      {/* One pour on arrival: metal runs into the casting half of the mark. */}
      <svg className="entry-pour" viewBox="0 0 320 250" aria-hidden="true" focusable="false">
        <defs>
          <linearGradient id="entry-heat" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="var(--heat-low)" /><stop offset=".45" stopColor="var(--heat)" /><stop offset="1" stopColor="var(--heat-high)" /></linearGradient>
          <clipPath id="entry-cast"><path d="M300 235V15h-66l-66 110v94l68-112v128z" /></clipPath>
        </defs>
        <path className="pour-model" d="M20 235V15h66l66 110v94L84 107v128z" />
        <path className="pour-mould" d="M300 235V15h-66l-66 110v94l68-112v128z" />
        <g clipPath="url(#entry-cast)"><rect className="pour-metal" x="160" y="15" width="145" height="222" fill="url(#entry-heat)" /></g>
      </svg>
      <div className="operator-entry-copy"><h2 id="entry-story-heading">Elk project op het juiste model</h2><p>Zie welk model elke AI-taak uitvoert, waar het draait en welke schakel nog ontbreekt.</p></div>
    </section>
  </main>;
}

function pressureLabel(value: SchedulerBudget["pressure_state"]): string {
  return { NORMAL: "normaal", ELEVATED: "verhoogd", HIGH: "hoog", CRITICAL: "kritiek" }[value];
}

function ThemeButton({ theme, onClick }: { theme: Theme; onClick: () => void }) {
  const Icon = theme === "dark" ? Moon : theme === "light" ? Sun : Monitor;
  const next = theme === "system" ? "donker" : theme === "dark" ? "licht" : "systeem";
  return <button className="theme-toggle" onClick={onClick} title={`Thema: ${theme}. Wissel naar ${next}.`} aria-label={`Thema wisselen naar ${next}`}><Icon size={15} /></button>;
}
