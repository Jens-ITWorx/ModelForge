import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, Ban, FlaskConical, RefreshCw, ShieldCheck } from "lucide-react";
import { api, ApiError, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import type { OperatorIdentity } from "../lib/api";
import { formatDecimal, formatDateTime } from "../lib/format";
import type {
  BenchmarkMetrics, BenchmarkRunCreate, BenchmarkRunResponse, BenchmarkSuite, CapabilityDeployment,
  CapabilityExperiment, DeploymentCandidate, ExecutionApproval, HardwareState, LabTarget, RuntimeProbe,
  RuntimeProfile,
} from "../types";

type Evidence = {
  suites: BenchmarkSuite[]; runs: BenchmarkRunResponse[]; candidates: DeploymentCandidate[];
  profiles: RuntimeProfile[]; approvals: ExecutionApproval[]; probes: RuntimeProbe[];
  hardware: HardwareState; deployments: CapabilityDeployment[]; routes: CapabilityExperiment[];
};
type DeploymentOption = { deployment: CapabilityDeployment; routes: CapabilityExperiment[] };
type CandidateOption = {
  candidate: DeploymentCandidate; target: LabTarget; profile: RuntimeProfile;
  node: HardwareState["nodes"][number]; approval: ExecutionApproval; deployments: DeploymentOption[];
};
type PendingStart = { body: BenchmarkRunCreate; idempotencyKey: string };

const activeStatuses = new Set(["accepted", "running", "cancel_requested"]);
const emptyHardware: HardwareState = { overview: { status: "unknown", inventory_state: "unknown", node_count: 0, accelerator_count: 0 }, nodes: [] };
const emptyEvidence: Evidence = { suites: [], runs: [], candidates: [], profiles: [], approvals: [], probes: [], hardware: emptyHardware, deployments: [], routes: [] };
const knownTargetKeys: ReadonlyArray<[keyof LabTarget, string]> = [
  ["deployment_candidate_id", "Kandidaat"], ["artifact_set_id", "Artifactset"],
  ["runtime_profile_id", "Runtimeprofiel"], ["compute_node_id", "Rekennode"],
  ["execution_approval_id", "LAB-uitvoeringsgoedkeuring"],
];

const usableApproval = (approval: ExecutionApproval, now = Date.now()) => approval.scope === "lab_execution"
  && approval.status === "approved" && !approval.stale && !approval.revoked_at
  && (!approval.expires_at || Date.parse(approval.expires_at) > now);

function exactCandidateOptions(evidence: Evidence): CandidateOption[] {
  return evidence.candidates.flatMap((candidate) => {
    if (candidate.channel !== "lab" || candidate.status !== "lab_ready" || candidate.production) return [];
    const profile = evidence.profiles.find((item) => item.id === candidate.runtime_profile_id
      && item.artifact_set_id === candidate.artifact_set_id && item.modality === "embedding");
    const node = evidence.hardware.nodes.find((item) => item.id === candidate.compute_node_id
      && item.enabled && item.liveness === "online" && item.lab_eligible && item.benchmark_eligible);
    const probe = evidence.probes.find((item) => item.id === candidate.runtime_probe_id
      && item.artifact_set_id === candidate.artifact_set_id
      && item.runtime_profile_id === candidate.runtime_profile_id
      && item.compute_node_id === candidate.compute_node_id);
    const approval = probe && evidence.approvals.find((item) => item.id === probe.execution_approval_id
      && item.artifact_set_id === candidate.artifact_set_id && usableApproval(item));
    if (!profile || !node || !probe || !approval) return [];
    const target: LabTarget = {
      deployment_candidate_id: candidate.id,
      artifact_set_id: candidate.artifact_set_id,
      runtime_profile_id: candidate.runtime_profile_id,
      compute_node_id: candidate.compute_node_id,
      execution_approval_id: approval.id,
    };
    const deployments = evidence.deployments.filter((deployment) => deployment.capability === "rag.embedding"
      && deployment.contract_version === 1 && deployment.channel === "experiment"
      && deployment.status === "candidate" && !deployment.production
      && deployment.deployment_candidate_id === candidate.id
      && deployment.artifact_set_id === target.artifact_set_id
      && deployment.runtime_profile_id === target.runtime_profile_id
      && deployment.compute_node_id === target.compute_node_id
      && deployment.execution_approval_id === target.execution_approval_id);
    const options = deployments.map((deployment) => ({
      deployment,
      routes: evidence.routes.filter((route) => route.status === "active"
        && route.capability === "rag.embedding" && route.contract_version === 1
        && route.capability_deployment_id === deployment.id
        && route.deployment.id === deployment.id && !route.deployment.production
        && route.deployment.channel === "experiment" && route.deployment.status === "candidate"
        && route.deployment.deployment_candidate_id === candidate.id
        && route.deployment.artifact_set_id === target.artifact_set_id
        && route.deployment.runtime_profile_id === target.runtime_profile_id
        && route.deployment.compute_node_id === target.compute_node_id
        && route.deployment.execution_approval_id === target.execution_approval_id),
    })).filter((option) => option.routes.length > 0);
    return options.length ? [{ candidate, target, profile, node, approval, deployments: options }] : [];
  });
}

function messageFor(cause: unknown): string {
  if (cause instanceof Error && cause.message) return cause.message;
  return "De benchmarkservice is niet bereikbaar. Vernieuw de gegevens en probeer opnieuw.";
}

function newIdempotencyKey(): string {
  if (typeof globalThis.crypto?.randomUUID === "function") return globalThis.crypto.randomUUID();
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  return [...bytes].map((value, index) => `${index === 4 || index === 6 || index === 8 || index === 10 ? "-" : ""}${value.toString(16).padStart(2, "0")}`).join("");
}

function finite(value: number | null | undefined): value is number { return typeof value === "number" && Number.isFinite(value); }
function milliseconds(value: number | null | undefined): string { return finite(value) ? `${formatDecimal(value, 1)} ms` : "Onbekend"; }
function bytes(value: number | null | undefined): string { return finite(value) ? `${formatDecimal(value / 1024 ** 3, 2)} GiB` : "Onbekend"; }
function percentage(value: number | null | undefined): string { return finite(value) ? `${formatDecimal(value * 100, 1)}%` : "Onbekend"; }
function dateTime(value: string | null | undefined): string {
  if (!value || !Number.isFinite(Date.parse(value))) return "Niet geregistreerd";
  return formatDateTime(value);
}
function statusClass(value: string): string { return value.toLowerCase().replaceAll("_", "-"); }
const statusWords: Record<string, string> = {
  accepted: "aanvaard", running: "bezig", cancel_requested: "annulering aangevraagd", completed: "voltooid",
  failed: "mislukt", cancelled: "geannuleerd", interrupted: "onderbroken",
};
function statusWord(value: string): string { return statusWords[value] ?? value.replaceAll("_", " "); }
function measuredWord(value: string): string { return value === "MEASURED" ? "Gemeten" : value === "UNKNOWN" ? "Onbekend" : value; }

export function BenchmarkWorkspace({ role = "viewer", active = true }: { role?: OperatorIdentity["role"]; active?: boolean }) {
  const [evidence, setEvidence] = useState<Evidence>(emptyEvidence);
  const [suiteId, setSuiteId] = useState("");
  const [candidateId, setCandidateId] = useState("");
  const [deploymentId, setDeploymentId] = useState("");
  const [routeId, setRouteId] = useState("");
  const [selectedRunId, setSelectedRunId] = useState("");
  const [selectedRun, setSelectedRun] = useState<BenchmarkRunResponse | null>(null);
  const [nextRunCursor, setNextRunCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMoreRuns, setLoadingMoreRuns] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [startNotice, setStartNotice] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [pendingStart, setPendingStart] = useState<PendingStart | null>(null);
  const mounted = useRef(false);
  const requestSequence = useRef(0);
  const startLock = useRef(false);
  const cancelLock = useRef(false);
  const historyPageLock = useRef(false);
  const hasLoadedOlderRuns = useRef(false);
  const latestHistoryPageBoundary = useRef<string | null>(null);
  const generation = operatorSessionVersion();
  const canOperate = role !== "viewer" && Boolean(operatorCredentialReference());
  const current = useCallback(() => mounted.current && active && role !== "viewer"
    && generation === operatorSessionVersion() && Boolean(operatorCredentialReference()), [active, generation, role]);

  const load = useCallback(async () => {
    if (!current()) return;
    const sequence = ++requestSequence.current;
    const valid = () => current() && sequence === requestSequence.current;
    setLoading(true); setRefreshError(null);
    try {
      const [suites, historyPage, candidates, profiles, approvals, probes, hardware, deployments, routes] = await Promise.all([
        api.benchmarkSuites(), api.benchmarkRunHistoryPage(), api.deploymentCandidates(), api.runtimeProfiles(),
        api.executionApprovals(), api.runtimeProbes(), api.hardware(), api.capabilityDeployments(), api.capabilityExperiments(),
      ]);
      if (!valid()) return;
      const runs = historyPage.runs;
      const keepOlderPages = hasLoadedOlderRuns.current;
      const historyBoundary = historyPageBoundary(runs);
      const boundaryChanged = historyBoundary !== latestHistoryPageBoundary.current;
      latestHistoryPageBoundary.current = historyBoundary;
      const nextEvidence: Evidence = { suites, runs, candidates, profiles, approvals, probes, hardware, deployments, routes };
      const options = exactCandidateOptions(nextEvidence);
      setEvidence((previous) => ({
        ...nextEvidence,
        runs: keepOlderPages ? mergeRuns(previous.runs, runs) : runs,
      }));
      if (!keepOlderPages || boundaryChanged) setNextRunCursor(historyPage.nextCursor);
      setSuiteId((previous) => suites.some((suite) => suite.id === previous && suite.capability === "rag.embedding@1")
        ? previous : suites.find((suite) => suite.capability === "rag.embedding@1")?.id ?? "");
      setCandidateId((previous) => options.some((option) => option.candidate.id === previous) ? previous : "");
      setDeploymentId((previous) => options.some((option) => option.deployments.some((item) => item.deployment.id === previous)) ? previous : "");
      setRouteId((previous) => options.some((option) => option.deployments.some((item) => item.routes.some((route) => route.id === previous))) ? previous : "");
      setSelectedRunId((previous) => keepOlderPages && previous
        ? previous : runs.some((run) => run.id === previous) ? previous : runs[0]?.id ?? "");
      setSelectedRun((previous) => keepOlderPages && previous && !runs.some((run) => run.id === previous.id)
        ? previous : runs.find((run) => run.id === previous?.id) ?? runs[0] ?? null);
    } catch (cause) {
      if (valid()) setRefreshError(messageFor(cause));
    } finally { if (valid()) setLoading(false); }
  }, [current]);

  useEffect(() => {
    mounted.current = true;
    if (active && canOperate) void load();
    return () => { mounted.current = false; requestSequence.current += 1; };
  }, [active, canOperate, generation, load]);

  const refreshRuns = useCallback(async () => {
    if (!current()) return;
    try {
      const [historyPage, detail] = await Promise.all([
        api.benchmarkRunHistoryPage(), selectedRunId ? api.benchmarkRun(selectedRunId).catch(() => null) : Promise.resolve(null),
      ]);
      if (!current()) return;
      const historyBoundary = historyPageBoundary(historyPage.runs);
      const boundaryChanged = historyBoundary !== latestHistoryPageBoundary.current;
      latestHistoryPageBoundary.current = historyBoundary;
      setEvidence((previous) => {
        const runs = mergeRuns(previous.runs, historyPage.runs);
        return { ...previous, runs: selectedRunId && detail ? upsertRun(runs, detail) : runs };
      });
      if (!hasLoadedOlderRuns.current || boundaryChanged) setNextRunCursor(historyPage.nextCursor);
      if (selectedRunId && detail) setSelectedRun(detail);
      else if (selectedRunId && !historyPage.runs.some((run) => run.id === selectedRunId)
        && !hasLoadedOlderRuns.current) setSelectedRunId(historyPage.runs[0]?.id ?? "");
      setRefreshError(null);
    } catch (cause) { if (current()) setRefreshError(messageFor(cause)); }
  }, [current, selectedRunId]);

  const loadMoreRuns = useCallback(async () => {
    const cursor = nextRunCursor;
    if (!cursor || historyPageLock.current || !current()) return;
    historyPageLock.current = true;
    setLoadingMoreRuns(true);
    setRefreshError(null);
    try {
      const page = await api.benchmarkRunHistoryPage(cursor);
      if (!current()) return;
      setEvidence((previous) => ({ ...previous, runs: mergeRuns(previous.runs, page.runs) }));
      setNextRunCursor(page.nextCursor);
      hasLoadedOlderRuns.current = true;
    } catch (cause) {
      if (current()) setRefreshError(messageFor(cause));
    } finally {
      historyPageLock.current = false;
      if (current()) setLoadingMoreRuns(false);
    }
  }, [current, nextRunCursor]);

  const runIsActive = evidence.runs.some((run) => activeStatuses.has(run.status));
  useEffect(() => {
    if (!active || !current() || !runIsActive) return undefined;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void refreshRuns();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [active, current, refreshRuns, runIsActive]);

  useEffect(() => {
    if (!active || !current() || !selectedRunId) { setSelectedRun(null); return undefined; }
    let live = true;
    setDetailLoading(true);
    api.benchmarkRun(selectedRunId).then((run) => {
      if (!live || !current()) return;
      setSelectedRun(run);
      setEvidence((previous) => ({ ...previous, runs: upsertRun(previous.runs, run) }));
    }).catch((cause: unknown) => { if (live && current()) setRefreshError(messageFor(cause)); })
      .finally(() => { if (live && current()) setDetailLoading(false); });
    return () => { live = false; };
  }, [active, current, selectedRunId]);

  const candidateOptions = exactCandidateOptions(evidence);
  const candidateOption = candidateOptions.find((option) => option.candidate.id === candidateId);
  const deploymentOption = candidateOption?.deployments.find((option) => option.deployment.id === deploymentId);
  const selectedRoute = deploymentOption?.routes.find((route) => route.id === routeId);
  const suite = evidence.suites.find((item) => item.id === suiteId && item.capability === "rag.embedding@1");
  const bindingReady = Boolean(suite && candidateOption && deploymentOption && selectedRoute
    && selectedRoute.capability_deployment_id === deploymentOption.deployment.id
    && selectedRoute.deployment.deployment_candidate_id === candidateOption.candidate.id
    && selectedRoute.deployment.artifact_set_id === candidateOption.target.artifact_set_id
    && selectedRoute.deployment.runtime_profile_id === candidateOption.target.runtime_profile_id
    && selectedRoute.deployment.compute_node_id === candidateOption.target.compute_node_id);

  function updateRuns(run: BenchmarkRunResponse) {
    setEvidence((previous) => ({ ...previous, runs: upsertRun(previous.runs, run) }));
    setSelectedRun(run); setSelectedRunId(run.id);
  }

  async function startRun() {
    if (startLock.current || !current() || !canOperate || !bindingReady || !suite || !candidateOption || !deploymentOption || !selectedRoute) return;
    let pending = pendingStart;
    if (!pending) {
      const body: BenchmarkRunCreate = {
        capability: "rag.embedding@1", suite_id: suite.id, target: candidateOption.target,
        deployment_id: deploymentOption.deployment.id, experiment_route_id: selectedRoute.id,
      };
      try { pending = { body, idempotencyKey: newIdempotencyKey() }; }
      catch { setStartError("Er kon geen veilige idempotentiesleutel gemaakt worden. Laad de pagina opnieuw en probeer opnieuw."); return; }
    }
    startLock.current = true; setStarting(true); setStartError(null); setStartNotice(null); setPendingStart(pending);
    const session = operatorSessionVersion();
    try {
      const run = await api.startBenchmarkRun(pending.body, pending.idempotencyKey);
      if (!current() || session !== operatorSessionVersion()) return;
      setPendingStart(null); updateRuns(run);
      setStartNotice(`Benchmark ${run.id} aanvaard. De resultaten worden bijgewerkt terwijl de vier aanroepen lopen.`);
    } catch (cause) {
      if (!current() || session !== operatorSessionVersion()) return;
      if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500) setPendingStart(null);
      setStartError(messageFor(cause));
    } finally { startLock.current = false; if (current()) setStarting(false); }
  }

  async function cancelRun(run: BenchmarkRunResponse) {
    if (cancelLock.current || !current() || !canOperate || !["accepted", "running"].includes(run.status)) return;
    cancelLock.current = true; setCancelling(true); setCancelError(null);
    try {
      const cancelled = await api.cancelBenchmarkRun(run.id);
      if (current()) updateRuns(cancelled);
    } catch (cause) { if (current()) setCancelError(messageFor(cause)); }
    finally { cancelLock.current = false; if (current()) setCancelling(false); }
  }

  return <div className="benchmark-workspace">
    <section className="benchmark-boundary panel" aria-labelledby="benchmark-boundary-title">
      <div className="benchmark-boundary-icon"><FlaskConical size={19} aria-hidden="true" /></div>
      <div><span className="eyebrow">Geïsoleerde LAB · rag.embedding@1</span><h2 id="benchmark-boundary-title">Prestatiebenchmark door operator</h2>
        <p>Dit start een bewaarde run van vier aanroepen op de gekozen LAB-kandidaat. Er wordt geen projectcorpus gebruikt, geen productieroute gewijzigd, geen kandidaat gepromoveerd en geen cutover uitgevoerd.</p>
        <span className="benchmark-boundary-note"><ShieldCheck size={14} aria-hidden="true" /> Productieverkeer blijft op zijn huidige route. Er schakelt niets automatisch om wanneer de run klaar is.</span>
      </div>
    </section>

    {!canOperate ? <p className="benchmark-readonly" role="status">Een operator- of beheerderssessie is vereist om de LAB-benchmarkgeschiedenis te lezen of runs te starten en te annuleren.</p> : null}
    {refreshError ? <div className="error-banner" role="alert"><strong>Benchmarkgegevens konden niet vernieuwd worden</strong><span>{refreshError}</span><button type="button" onClick={() => void load()}>Gegevens opnieuw laden</button></div> : null}
    {loading ? <div className="state-card" role="status"><span className="state-spinner" />Benchmarksuite, exacte LAB-koppelingen en runhistoriek van deze operator laden…</div> : null}
    {canOperate ? <>
      <section className="benchmark-overview-grid" aria-label="Selectie van benchmarksuite en doel">
        <article className="panel benchmark-suite-card">
          <div className="panel-header"><div><span className="eyebrow">Onveranderlijke suite</span><h2>Gekozen benchmark</h2></div><Activity size={19} aria-hidden="true" /></div>
          {evidence.suites.filter((item) => item.capability === "rag.embedding@1").length ? <>
            <label>Prestatiesuite<select value={suiteId} disabled={Boolean(pendingStart) || starting} onChange={(event) => setSuiteId(event.target.value)}>
              <option value="">Kies een onveranderlijke suite</option>{evidence.suites.filter((item) => item.capability === "rag.embedding@1").map((item) => <option key={item.id} value={item.id}>{item.key} · revisie {item.revision}</option>)}
            </select></label>
            {suite ? <dl className="benchmark-facts">
              <Fact label="Capability" value={suite.capability} /><Fact label="Suitesleutel" value={suite.key} />
              <Fact label="Suiterevisie" value={String(suite.revision)} /><Fact label="Datasetrevisie" value={suite.dataset_revision} />
              <Fact label="Vaste aanroepen" value="4" /><Fact label="Onveranderlijk sinds" value={dateTime(suite.immutable_at)} />
            </dl> : <p>Kies de vastgepinde suiterevisie voor je een run start.</p>}
          </> : <p>Er is geen onveranderlijke prestatiesuite voor RAG-embeddings beschikbaar.</p>}
        </article>

        <article className="panel benchmark-target-card">
          <div className="panel-header"><div><span className="eyebrow">Exacte LAB-koppeling</span><h2>Kies het doel van de run</h2></div><ShieldCheck size={19} aria-hidden="true" /></div>
          <fieldset disabled={Boolean(pendingStart) || starting}>
            <label>LAB-klare embeddingkandidaat<select value={candidateId} onChange={(event) => { setCandidateId(event.target.value); setDeploymentId(""); setRouteId(""); }}>
              <option value="">Kies een geschikte kandidaat</option>{candidateOptions.map((option) => <option key={option.candidate.id} value={option.candidate.id}>{option.candidate.id} · {option.profile.name} · {option.node.display_name}</option>)}
            </select></label>
            <label>Capability-deployment<select value={deploymentId} disabled={!candidateOption} onChange={(event) => { setDeploymentId(event.target.value); setRouteId(""); }}>
              <option value="">Kies de deployment van de kandidaat</option>{candidateOption?.deployments.map(({ deployment }) => <option key={deployment.id} value={deployment.id}>{deployment.id} · {deployment.channel} · {deployment.status}</option>)}
            </select></label>
            <label>Actieve experimentroute<select value={routeId} disabled={!deploymentOption} onChange={(event) => setRouteId(event.target.value)}>
              <option value="">Kies de bijbehorende route</option>{deploymentOption?.routes.map((route) => <option key={route.id} value={route.id}>{route.route_key} · {route.id} · {route.purpose}</option>)}
            </select></label>
          </fieldset>
          {candidateOption ? <dl className="benchmark-facts">
            {knownTargetKeys.map(([key, label]) => <Fact key={key} label={label} value={candidateOption.target[key]} />)}
            <Fact label="Geschiktheid van node" value="Online · geschikt voor LAB · geschikt voor benchmark" />
          </dl> : <p>Alleen online LAB-nodes die voor benchmarks geschikt zijn, met een actuele passende goedkeuring en een exacte actieve route, worden aangeboden.</p>}
          {candidateId && !candidateOption ? <p className="benchmark-inline-warning">De gekozen kandidaat komt niet meer overeen met het actuele bewijs. Vernieuw de gegevens voor je start.</p> : null}
        </article>
      </section>

      <section className="panel benchmark-start-panel" aria-labelledby="benchmark-start-title">
        <div><span className="eyebrow">Expliciete operatoractie</span><h2 id="benchmark-start-title">Een begrensde run starten</h2>
          <p>De server controleert de kandidaat, goedkeuring, deployment en route opnieuw voor de run vertrekt. De invoer blijft binnen de vaste suite; de browser verstuurt of bewaart geen verzoektekst.</p>
        </div>
        <button type="button" className="benchmark-primary-action" disabled={!bindingReady || starting || !current()} onClick={() => void startRun()}>
          <FlaskConical size={15} aria-hidden="true" />{starting ? "Benchmark starten…" : pendingStart ? "Zelfde startverzoek opnieuw proberen" : "Benchmark starten"}
        </button>
        {pendingStart ? <small role="status">De uitkomst van de start is niet bevestigd. Opnieuw proberen gebruikt dezelfde idempotentiesleutel en hetzelfde exacte doel.</small> : null}
        {startError ? <p role="alert" className="error-banner"><strong>Run is niet bevestigd</strong><span>{startError}</span></p> : null}
        {startNotice ? <p role="status" className="benchmark-success">{startNotice}</p> : null}
      </section>

      <section className="benchmark-history-layout" aria-label="Historiek en resultaten van benchmarkruns">
        <article className="panel benchmark-history">
          <div className="panel-header"><div><span className="eyebrow">Historiek van deze operator · nieuwste eerst</span><h2>Benchmarkruns</h2></div><button type="button" className="icon-action" aria-label="Benchmarkruns vernieuwen" onClick={() => void refreshRuns()}><RefreshCw size={15} /></button></div>
          {evidence.runs.length ? <ul className="benchmark-run-list">{evidence.runs.map((run) => <li key={run.id}>
            <button type="button" className={run.id === selectedRunId ? "benchmark-run-row selected" : "benchmark-run-row"} aria-pressed={run.id === selectedRunId} onClick={() => setSelectedRunId(run.id)}>
              <span className="benchmark-run-summary"><strong>{run.contract.suite_key || run.id}</strong><small>{run.id} · {dateTime(run.created_at)}</small></span>
              <span className={`status-chip ${statusClass(run.status)}`}>{statusWord(run.status)}</span>
              <span className="benchmark-run-progress">{run.progress.completed_invocations}/{run.progress.total_invocations}</span>
            </button>
          </li>)}</ul> : <p className="empty">Er zijn geen benchmarkruns geregistreerd voor deze operator.</p>}
          {nextRunCursor ? <button type="button" className="benchmark-load-more" disabled={loadingMoreRuns || loading} onClick={() => void loadMoreRuns()}>
            {loadingMoreRuns ? "Oudere runs laden…" : "Meer runs laden"}
          </button> : null}
        </article>

        <article className="panel benchmark-detail" aria-live="polite">
          {selectedRun ? <RunDetail run={selectedRun} loading={detailLoading} cancelling={cancelling}
            cancelError={cancelError} onCancel={() => void cancelRun(selectedRun)} />
            : <div className="benchmark-empty-detail"><FlaskConical size={24} aria-hidden="true" /><h2>Runresultaten</h2><p>Kies een run in de historiek of start een nieuwe begrensde benchmark.</p></div>}
        </article>
      </section>
    </> : null}
  </div>;
}

function upsertRun(runs: BenchmarkRunResponse[], run: BenchmarkRunResponse): BenchmarkRunResponse[] {
  return mergeRuns(runs, [run]);
}

function historyPageBoundary(runs: BenchmarkRunResponse[]): string | null {
  const first = runs[0];
  const last = runs[runs.length - 1];
  return first && last ? `${first.created_at}:${first.id}:${last.created_at}:${last.id}` : null;
}

function mergeRuns(existing: BenchmarkRunResponse[], incoming: BenchmarkRunResponse[]): BenchmarkRunResponse[] {
  const byId = new Map(existing.map((run) => [run.id, run]));
  incoming.forEach((run) => byId.set(run.id, run));
  return [...byId.values()].sort((left, right) => {
    const timeDifference = Date.parse(right.created_at) - Date.parse(left.created_at);
    if (Number.isFinite(timeDifference) && timeDifference !== 0) return timeDifference;
    return right.id.localeCompare(left.id);
  });
}

function Fact({ label, value }: { label: string; value: string | number }) {
  return <div><dt>{label}</dt><dd>{value}</dd></div>;
}

function RunDetail({ run, loading, cancelling, cancelError, onCancel }: {
  run: BenchmarkRunResponse; loading: boolean; cancelling: boolean; cancelError: string | null; onCancel: () => void;
}) {
  const progress = Math.max(0, Math.min(run.progress.total_invocations, run.progress.completed_invocations));
  const canCancel = run.status === "accepted" || run.status === "running";
  return <div className="benchmark-run-detail">
    <header className="benchmark-run-detail-header">
      <div><span className="eyebrow">{run.capability} · {run.contract.suite_key}</span><h2>Runresultaten</h2><code>{run.id}</code></div>
      <span className={`status-chip ${statusClass(run.status)}`}>{statusWord(run.status)}</span>
    </header>
    <div className="benchmark-progress-summary">
      <div><strong>{progress}/{run.progress.total_invocations}</strong><span>voltooide aanroepen</span></div>
      {run.progress.active_case ? <div><strong>{run.progress.active_case}</strong><span>actieve case</span></div> : null}
      {run.progress.active_case ? <div><strong>Bezig</strong><span>voortgang wordt automatisch bijgewerkt</span></div> : null}
      {loading ? <span className="muted">Rundetails vernieuwen…</span> : null}
    </div>
    <progress max={run.progress.total_invocations} value={progress} aria-label="Voortgang van benchmarkaanroepen" />
    {canCancel ? <button type="button" className="danger benchmark-cancel" disabled={cancelling} onClick={onCancel}><Ban size={14} aria-hidden="true" />{cancelling ? "Annulering aanvragen…" : "Run annuleren"}</button> : null}
    {run.status === "cancel_requested" ? <p className="benchmark-inline-warning">Annulering is aangevraagd. De actieve LAB-subrun wordt gestopt.</p> : null}
    {run.failure_code ? <p className="benchmark-inline-error" role="alert"><strong>Run mislukt</strong><code>{run.failure_code}</code></p> : null}
    {cancelError ? <p className="error-banner" role="alert"><strong>Annulering is niet bevestigd</strong><span>{cancelError}</span></p> : null}

    <section aria-labelledby="benchmark-metrics-title"><div className="benchmark-section-heading"><span className="eyebrow">Gemeten bewijs</span><h3 id="benchmark-metrics-title">Prestatiemetingen</h3></div><Metrics metrics={run.results.metrics} /></section>
    <section className="benchmark-quality-note" aria-label="Kwaliteitsmetingen van project">
      <span className="status-chip degraded">Onbekend</span><div><strong>Projectkwaliteit wordt door deze suite niet gemeten.</strong><p>Deze prestatierun heeft geen projectcorpus of relevantielabels. Recall@k, MRR en NDCG@k blijven onbekend.</p></div>
    </section>
    <section aria-labelledby="benchmark-attempts-title"><div className="benchmark-section-heading"><span className="eyebrow">Toegestane gatewaywaarnemingen</span><h3 id="benchmark-attempts-title">Aanroephistoriek</h3></div>
      {run.results.execution.attempts.length ? <ul className="benchmark-attempt-list">{run.results.execution.attempts.map((attempt) => <li key={attempt.lab_run_id}>
        <div><strong>{attempt.case_id}</strong><small>LAB-run {attempt.lab_run_id}</small></div>
        <span className={`status-chip ${statusClass(attempt.status)}`}>{attempt.failure_code ?? statusWord(attempt.status)}</span>
        <span>{attempt.gateway.cold === null ? "Koud/warm onbekend" : attempt.gateway.cold ? "Koud" : "Warm"}</span>
        <span>Totaal {milliseconds(attempt.gateway.total_latency_ms)}</span>
      </li>)}</ul> : <p className="empty">Aanroepbewijs verschijnt zodra elke case klaar is.</p>}
    </section>
    <details className="benchmark-provenance"><summary>Herkomst van de run</summary>
      <dl className="benchmark-facts">
        <Fact label="Capability-deployment" value={run.capability_deployment_id} />
        <Fact label="Deployment" value={run.contract.deployment_id} />
        <Fact label="SHA van modelversie" value={run.contract.model_revision_sha ?? "Onbekend"} />
        <Fact label="Artifact-SHA-256" value={run.contract.artifact_sha256 ?? "Onbekend"} />
        <Fact label="Suiterevisie" value={`${run.contract.suite_key} · ${run.contract.suite_revision}`} />
        <Fact label="Datasetrevisie" value={run.contract.dataset_revision} />
        <Fact label="Gestart" value={dateTime(run.contract.started_at)} />
        <Fact label="Voltooid" value={dateTime(run.completed_at ?? run.contract.completed_at)} />
        <Fact label="Omgeving vergelijkbaar" value={run.results.metrics.environment_comparable ? "Ja" : "Nee"} />
        <Fact label="Vastgepinde momentopname van doel" value={snapshotSummary(run.target_snapshot)} />
      </dl>
      <details className="benchmark-environment"><summary>Vastgelegde runtime-omgeving</summary><pre>{run.contract.environment === null ? "Onbekend" : JSON.stringify(run.contract.environment, null, 2)}</pre></details>
    </details>
    {run.status === "completed" ? <p className="benchmark-completion-note">Deze run registreert alleen LAB-bewijs. Beoordeel de resultaten apart voor je de beheerde levenscyclusflow gebruikt; voltooiing wijzigt de productieroutering niet.</p> : null}
  </div>;
}

function snapshotSummary(snapshot: Record<string, unknown>): string {
  const values = knownTargetKeys.flatMap(([key]) => typeof snapshot[key] === "string" ? [snapshot[key] as string] : []);
  return values.length ? values.join(" · ") : "Vastgepind door de backend; velden zijn niet beschikbaar in dit antwoord.";
}

function Metrics({ metrics }: { metrics: BenchmarkMetrics }) {
  return <div className="benchmark-metric-groups">
    <div className="benchmark-metric-grid">
      <Metric label="Latentie eerste verzoek" value={milliseconds(metrics.initial_request_latency_ms)} detail="Eerste waargenomen totale gatewaylatentie; niet als koud gemarkeerd" />
      <Metric label="Koude lading · p50 / p95" value={`${milliseconds(metrics.cold_load_latency_ms.p50)} / ${milliseconds(metrics.cold_load_latency_ms.p95)}`} detail={`${metrics.cold_load_latency_ms.samples} gemeten koude ladingen`} />
      <Metric label="Warm verzoek · p50 / p95" value={`${milliseconds(metrics.warm_latency_ms.p50)} / ${milliseconds(metrics.warm_latency_ms.p95)}`} detail={`${metrics.warm_latency_ms.samples} gemeten warme aanroepen`} />
      <Metric label="Totale latentie · p50 / p95" value={`${milliseconds(metrics.total_latency_ms.p50)} / ${milliseconds(metrics.total_latency_ms.p95)}`} detail={`${metrics.total_latency_ms.samples} waargenomen aanroepen`} />
      <Metric label="Vectoren per inferentieseconde" value={finite(metrics.throughput.successful_vectors_per_inference_second) ? formatDecimal(metrics.throughput.successful_vectors_per_inference_second, 2) : "Onbekend"} detail={`${metrics.throughput.measured_vectors} gemeten vectoren · ${metrics.throughput.inference_samples} inferentiesamples`} />
      <Metric label="Dekking van geslaagde vectoren" value={percentage(metrics.throughput.successful_vectors_coverage)} detail="Gemeten vectoren gedeeld door geslaagde aanroepen" />
      <Metric label="Waargenomen aanroepen per seconde" value={finite(metrics.throughput.successful_calls_per_observed_second) ? formatDecimal(metrics.throughput.successful_calls_per_observed_second, 2) : "Onbekend"} detail={finite(metrics.throughput.observed_elapsed_ms) ? `${formatDecimal(metrics.throughput.observed_elapsed_ms, 1)} ms waargenomen verstreken tijd` : "Waargenomen duur onbekend"} />
      <Metric label="Foutpercentage" value={percentage(metrics.failures.rate)} detail={`${metrics.failures.failed} mislukt van ${metrics.failures.attempted} geprobeerd`} />
    </div>
    <section className="benchmark-telemetry" aria-label="GPU- en VRAM-telemetrie van het gekozen doel">
      <div className="benchmark-telemetry-heading"><span className="eyebrow">Workersamples van het gekozen doel</span><strong>{metrics.gpu_vram.target_matched_samples} waarnemingen · {metrics.gpu_vram.target_accelerator_uuid ?? "accelerator onbekend"}</strong></div>
      <div className="benchmark-metric-grid benchmark-telemetry-grid">
        <Metric label="GPU-telemetrie" value={measuredWord(metrics.gpu_vram.telemetry_status)} detail={`${metrics.gpu_vram.measured_samples} gemeten resourcesamples`} />
        <Metric label="Piek gebruikt VRAM" value={metrics.gpu_vram.vram_status === "MEASURED" ? bytes(metrics.gpu_vram.peak_used_vram_bytes) : "Onbekend"} detail={`VRAM-status: ${measuredWord(metrics.gpu_vram.vram_status)}`} />
        <Metric label="Piek VRAM van proces" value={metrics.gpu_vram.vram_status === "MEASURED" ? bytes(metrics.gpu_vram.peak_process_used_vram_bytes) : "Onbekend"} detail="Alleen metingen van het gekozen doel zijn opgenomen" />
        <Metric label="Minimaal vrij VRAM" value={metrics.gpu_vram.vram_status === "MEASURED" ? bytes(metrics.gpu_vram.minimum_free_vram_bytes) : "Onbekend"} detail="Alleen metingen van het gekozen doel zijn opgenomen" />
        <Metric label="Piek GPU-gebruik" value={metrics.gpu_vram.gpu_utilization_status === "MEASURED" && finite(metrics.gpu_vram.peak_gpu_utilization_percent) ? `${formatDecimal(metrics.gpu_vram.peak_gpu_utilization_percent, 1)}%` : "Onbekend"} detail={`Status GPU-gebruik: ${measuredWord(metrics.gpu_vram.gpu_utilization_status)}`} />
        <Metric label="Telemetriebron" value={metrics.gpu_vram.source ?? "Onbekend"} detail="Resourcewaarnemingen zijn aan het doel gebonden" />
      </div>
    </section>
  </div>;
}

function Metric({ label, value, detail }: { label: string; value: string; detail: string }) {
  return <article className="benchmark-metric-card"><span>{label}</span><strong>{value}</strong><small>{detail}</small></article>;
}
