import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, Ban, FlaskConical, RefreshCw, ShieldCheck } from "lucide-react";
import { api, ApiError, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import type { OperatorIdentity } from "../lib/api";
import { formatDecimal, formatDateTime, formatNumber } from "../lib/format";
import type {
  CapabilityDeployment, CapabilityExperiment, DeploymentCandidate, ExecutionApproval,
  HardwareState, LabExecutionRunResponse, LabExecutionStartRequest, LabInput, LabLimits,
  LabPreflightResponse, LabTarget, RuntimeProbe, RuntimeProfile,
} from "../types";

const limits: LabLimits = {
  timeout_seconds: 60,
  queue_timeout_seconds: 10,
  retention_seconds: 300,
  max_output_bytes: 65536,
  concurrency: 1,
};
const MAX_TEXT_CHARACTERS = 8192;
const MAX_REQUEST_BYTES = 48 * 1024;
const activeStatuses = new Set<LabExecutionRunResponse["status"]>([
  "accepted", "preparing", "queued", "running", "cancel_requested",
]);
const cancelableStatuses = new Set<LabExecutionRunResponse["status"]>([
  "accepted", "preparing", "queued", "running",
]);
const emptyHardware: HardwareState = {
  overview: { status: "unknown", inventory_state: "unknown", node_count: 0, accelerator_count: 0 },
  nodes: [],
};
const emptyEvidence: Evidence = {
  candidates: [], profiles: [], approvals: [], probes: [], hardware: emptyHardware, deployments: [], routes: [],
};
const targetFacts: ReadonlyArray<[keyof LabTarget, string]> = [
  ["deployment_candidate_id", "LAB-kandidaat"], ["artifact_set_id", "Artifactset"],
  ["runtime_profile_id", "Runtimeprofiel"], ["compute_node_id", "Rekennode"],
  ["execution_approval_id", "LAB-uitvoeringsgoedkeuring"],
];
const blockerDescriptions: Record<string, string> = {
  INPUT_LIMIT_EXCEEDED: "De tekst overschrijdt een ingestelde limiet voor items of tekens. Verkort het voorbeeld.",
  PAYLOAD_LIMIT_EXCEEDED: "Het gecodeerde verzoek overschrijdt de ingestelde gatewaylimiet. Verkort het voorbeeld.",
  CAPABILITY_CONTRACT_UNAVAILABLE: "Het contract rag.embedding@1 is niet beschikbaar in deze serverconfiguratie.",
  CANDIDATE_NOT_FOUND: "De gekozen kandidaat bestaat niet meer. Vernieuw het LAB-bewijs.",
  CANDIDATE_NOT_LAB_READY: "De kandidaat komt niet langer in aanmerking voor LAB-uitvoering.",
  TARGET_IDENTITY_MISMATCH: "Het gekozen artifact, profiel of de gekozen node komt niet meer overeen met de kandidaat.",
  EVIDENCE_MISSING: "Vereist bewijs voor kandidaat, profiel, node, probe of goedkeuring ontbreekt.",
  EVIDENCE_IDENTITY_MISMATCH: "Het beoordeelde bewijs hoort bij een ander exact doel.",
  CAPABILITY_PROFILE_MISMATCH: "Het gekozen runtimeprofiel ondersteunt geen tekst-embeddings.",
  RUNTIME_POLICY_UNSUPPORTED: "LAB-uitvoering vereist offline runtime-uitvoering met uitgeschakelde externe code.",
  NODE_NOT_READY: "De rekennode is niet meer online, ingeschakeld en geschikt voor LAB.",
  ASSESSMENT_STALE_OR_BLOCKED: "Het compatibiliteitsbewijs is verouderd of heeft onopgeloste blokkades. Bekijk het runtimebewijs.",
  LAB_APPROVAL_STALE: "De exacte LAB-goedkeuring is verlopen, ingetrokken of komt niet meer overeen met het actuele bewijs.",
  ARTIFACT_EVIDENCE_MISSING: "Actueel artifactbewijs is niet beschikbaar.",
  PROBE_NOT_COMPLETED: "Een geslaagd afgeronde probe voor dit exacte doel is vereist.",
  PROBE_OUTPUT_INVALID: "De afgeronde probe bewijst het embedding-uitvoercontract niet.",
  PROBED_ACCELERATOR_MISSING: "De accelerator die de probe gebruikte, is niet meer beschikbaar op deze node.",
};
const apiErrorDescriptions: Record<string, string> = {
  LAB_TARGET_NOT_FOUND: "De gekozen LAB-deployment is niet meer beschikbaar. Vernieuw het bewijs.",
  LAB_TARGET_MISMATCH: "De deployment-identiteit komt niet meer overeen met de gekozen kandidaat.",
  LAB_TARGET_NOT_ROUTABLE: "De exacte experimentdeployment of de actieve route is gewijzigd. Vernieuw het bewijs.",
  LAB_TARGET_CHANGED: "Het gekozen doel is gewijzigd na aanvaarding. Bekijk het actuele bewijs voor je een nieuwe run start.",
  LAB_TARGET_EVIDENCE_MISSING: "Vereist bewijs voor deployment of accelerator is niet beschikbaar.",
  LAB_APPROVAL_STALE: "De exacte LAB-goedkeuring is verouderd of ontbreekt. Bekijk de goedkeuring en vernieuw het bewijs.",
  LAB_ADMISSION_BLOCKED: "De laatste toelatingscontrole van de server vond een blokkade. Bekijk de gemelde redenen.",
  LAB_INPUT_NOT_SUPPORTED: "Dit uitvoeringsendpoint voor operators ondersteunt alleen tekst-embeddings.",
  LAB_IDEMPOTENCY_CONFLICT: "Deze herpoging-sleutel hoort al bij een ander verzoek. Vernieuw en controleer het doel opnieuw.",
  LAB_IDEMPOTENCY_KEY_INVALID: "De herpoging-sleutel is geweigerd. Probeer opnieuw met een nieuwe preflight na het vernieuwen.",
  LAB_RUN_NOT_FOUND: "Deze run is niet meer beschikbaar voor de huidige operatorsessie.",
  REQUEST_PAYLOAD_EXPIRED: "De kortlevende invoerpayload is verlopen voor de uitvoering klaar was.",
  REQUEST_TIMEOUT: "De run overschreed zijn begrensde wachtrij- of uitvoeringstijd.",
  LAB_WORKER_LEASE_STALE: "De worker stopte met rapporteren voor de run klaar was. De run is onderbroken.",
};
const statusLabel: Record<LabExecutionRunResponse["status"], string> = {
  accepted: "aanvaard", preparing: "voorbereiden", queued: "in wachtrij", running: "bezig",
  cancel_requested: "annulering aangevraagd", completed: "voltooid", failed: "mislukt",
  cancelled: "geannuleerd", interrupted: "onderbroken",
};
const statusCopy: Record<LabExecutionRunResponse["status"], string> = {
  accepted: "De server heeft de run aanvaard. De toelating door de scheduler is in afwachting.",
  preparing: "Het gekozen model wordt voorbereid op zijn LAB-node.",
  queued: "De run staat in de wachtrij voor de gekozen LAB-deployment.",
  running: "De worker voert het begrensde tekst-embeddingverzoek uit.",
  cancel_requested: "Annulering is aangevraagd. De worker bevestigt die op een veilig punt.",
  completed: "De begrensde run is voltooid.",
  failed: "De begrensde run is mislukt. Bekijk de bijbehorende foutcode.",
  cancelled: "De worker heeft de annulering bevestigd.",
  interrupted: "De run is onderbroken voor hij klaar was.",
};

type Evidence = {
  candidates: DeploymentCandidate[];
  profiles: RuntimeProfile[];
  approvals: ExecutionApproval[];
  probes: RuntimeProbe[];
  hardware: HardwareState;
  deployments: CapabilityDeployment[];
  routes: CapabilityExperiment[];
};
type DeploymentOption = { deployment: CapabilityDeployment; routes: CapabilityExperiment[] };
type CandidateOption = {
  candidate: DeploymentCandidate;
  target: LabTarget;
  profile: RuntimeProfile;
  node: HardwareState["nodes"][number];
  approval: ExecutionApproval;
  deployments: DeploymentOption[];
};
type PendingStart = { body: LabExecutionStartRequest; idempotencyKey: string };
type PreflightState = { key: string; response: LabPreflightResponse };
type Problem = { code: string; message: string; status?: number; correlationId?: string; blockers: string[] };

function usableApproval(approval: ExecutionApproval, now = Date.now()): boolean {
  return approval.scope === "lab_execution" && approval.status === "approved" && !approval.stale
    && !approval.revoked_at && (!approval.expires_at || Date.parse(approval.expires_at) > now);
}

function exactCandidateOptions(evidence: Evidence): CandidateOption[] {
  return evidence.candidates.flatMap((candidate) => {
    if (candidate.channel !== "lab" || candidate.status !== "lab_ready" || candidate.production) return [];
    const profile = evidence.profiles.find((item) => item.id === candidate.runtime_profile_id
      && item.artifact_set_id === candidate.artifact_set_id && item.modality === "embedding");
    const node = evidence.hardware.nodes.find((item) => item.id === candidate.compute_node_id
      && item.enabled && item.liveness === "online" && item.lab_eligible);
    const probe = evidence.probes.find((item) => item.id === candidate.runtime_probe_id
      && item.artifact_set_id === candidate.artifact_set_id
      && item.runtime_profile_id === candidate.runtime_profile_id
      && item.compute_node_id === candidate.compute_node_id
      && item.compatibility_assessment_id === candidate.compatibility_assessment_id
      && item.status === "completed" && !item.cancel_requested && !item.failure_code);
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
      && deployment.execution_approval_id === target.execution_approval_id
      && deployment.accelerator_id.length > 0);
    const options = deployments.map((deployment) => ({
      deployment,
      routes: evidence.routes.filter((route) => route.status === "active"
        && route.capability === "rag.embedding" && route.contract_version === 1
        && route.capability_deployment_id === deployment.id
        && route.deployment.id === deployment.id && !route.deployment.production
        && route.deployment.capability === "rag.embedding" && route.deployment.contract_version === 1
        && route.deployment.channel === "experiment" && route.deployment.status === "candidate"
        && route.deployment.deployment_candidate_id === candidate.id
        && route.deployment.artifact_set_id === target.artifact_set_id
        && route.deployment.runtime_profile_id === target.runtime_profile_id
        && route.deployment.compute_node_id === target.compute_node_id
        && route.deployment.execution_approval_id === target.execution_approval_id
        && route.deployment.accelerator_id === deployment.accelerator_id),
    })).filter((option) => option.routes.length > 0);
    return options.length ? [{ candidate, target, profile, node, approval, deployments: options }] : [];
  });
}

function randomIdempotencyKey(): string {
  if (typeof globalThis.crypto?.randomUUID === "function") return globalThis.crypto.randomUUID();
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  return [...bytes].map((value, index) => `${[4, 6, 8, 10].includes(index) ? "-" : ""}${value.toString(16).padStart(2, "0")}`).join("");
}

function summarizeError(cause: unknown): Problem {
  if (cause instanceof ApiError) {
    const code = cause.code && /^[A-Z0-9_]{1,80}$/.test(cause.code) ? cause.code : `HTTP_${cause.status}`;
    const blockers = Array.isArray(cause.details.blockers)
      ? cause.details.blockers.filter((item): item is string => typeof item === "string" && /^[A-Z_]{1,80}$/.test(item))
      : [];
    return {
      code,
      message: apiErrorDescriptions[code] ?? `De LAB-service gaf HTTP ${cause.status} terug. Gebruik de foutcode en de correlatie-ID bij het nakijken van logs.`,
      status: cause.status,
      correlationId: cause.correlationId,
      blockers,
    };
  }
  return {
    code: "NETWORK_OUTCOME_UNKNOWN",
    message: "Er is geen bevestigd antwoord ontvangen. Controleer de sessie en de verbinding voor je opnieuw probeert.",
    blockers: [],
  };
}

function secureKey(target: LabTarget, deploymentId: string, routeId: string, text: string): string {
  return JSON.stringify([target, deploymentId, routeId, text]);
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function finite(value: unknown): value is number { return typeof value === "number" && Number.isFinite(value); }
function bytes(value: unknown): string { return finite(value) && value >= 0 ? `${formatDecimal(value / 1024 ** 3, 2)} GiB` : "Onbekend"; }
function metric(value: unknown, suffix = ""): string { return finite(value) ? `${formatDecimal(value, 1)}${suffix}` : "Onbekend"; }
function dateTime(value: string | null | undefined): string {
  if (!value || !Number.isFinite(Date.parse(value))) return "Onbekend";
  return formatDateTime(value);
}
function duration(start: string, end: string): string {
  const from = Date.parse(start);
  const to = Date.parse(end);
  return Number.isFinite(from) && Number.isFinite(to) && to >= from ? `${(to - from).toFixed(0)} ms` : "Onbekend";
}
function statusClass(value: string): string { return value.toLowerCase().replaceAll("_", "-"); }
function blockerCopy(code: string): string { return blockerDescriptions[code] ?? "De server meldde een onopgeloste blokkade. Bekijk het actuele LAB-bewijs voor je opnieuw probeert."; }

export function LabExecutionWorkspace({ role = "viewer", active = true }: { role?: OperatorIdentity["role"]; active?: boolean }) {
  const [evidence, setEvidence] = useState<Evidence>(emptyEvidence);
  const [candidateId, setCandidateId] = useState("");
  const [deploymentId, setDeploymentId] = useState("");
  const [routeId, setRouteId] = useState("");
  const [text, setText] = useState("");
  const [preflight, setPreflight] = useState<PreflightState | null>(null);
  const [activeRun, setActiveRun] = useState<LabExecutionRunResponse | null>(null);
  const [pendingStart, setPendingStart] = useState<PendingStart | null>(null);
  const [loadProblem, setLoadProblem] = useState<Problem | null>(null);
  const [preflightProblem, setPreflightProblem] = useState<Problem | null>(null);
  const [startProblem, setStartProblem] = useState<Problem | null>(null);
  const [runProblem, setRunProblem] = useState<Problem | null>(null);
  const [loading, setLoading] = useState(false);
  const [preflighting, setPreflighting] = useState(false);
  const [starting, setStarting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [refreshingRun, setRefreshingRun] = useState(false);
  const [runIsStale, setRunIsStale] = useState(false);
  const [lastConfirmedReadAt, setLastConfirmedReadAt] = useState<string | null>(null);
  const mounted = useRef(false);
  const loadSequence = useRef(0);
  const preflightSequence = useRef(0);
  const readLock = useRef(false);
  const runRevision = useRef(0);
  const startLock = useRef(false);
  const cancelLock = useRef(false);
  const generation = operatorSessionVersion();
  const canOperate = role !== "viewer" && Boolean(operatorCredentialReference());
  const current = useCallback(() => mounted.current && active && role !== "viewer"
    && generation === operatorSessionVersion() && Boolean(operatorCredentialReference()), [active, generation, role]);

  const load = useCallback(async () => {
    if (!current()) return;
    const sequence = ++loadSequence.current;
    const valid = () => current() && sequence === loadSequence.current;
    setLoading(true);
    setLoadProblem(null);
    setPreflight(null);
    setPreflightProblem(null);
    setText("");
    setCandidateId("");
    setDeploymentId("");
    setRouteId("");
    preflightSequence.current += 1;
    try {
      const [candidates, profiles, approvals, probes, hardware, deployments, routes] = await Promise.all([
        api.deploymentCandidates(), api.runtimeProfiles(), api.executionApprovals(), api.runtimeProbes(),
        api.hardware(), api.capabilityDeployments(), api.capabilityExperiments(),
      ]);
      if (!valid()) return;
      setEvidence({ candidates, profiles, approvals, probes, hardware, deployments, routes });
    } catch (cause) {
      if (!valid()) return;
      setEvidence(emptyEvidence);
      setLoadProblem(summarizeError(cause));
    } finally { if (valid()) setLoading(false); }
  }, [current]);

  useEffect(() => {
    mounted.current = true;
    if (active && canOperate) void load();
    else if (!canOperate || generation !== operatorSessionVersion()) {
      setText("");
      setPreflight(null);
      setPendingStart(null);
    }
    return () => { mounted.current = false; loadSequence.current += 1; preflightSequence.current += 1; };
  }, [active, canOperate, generation, load]);

  const candidateOptions = exactCandidateOptions(evidence);
  const candidateOption = candidateOptions.find((option) => option.candidate.id === candidateId);
  const deploymentOption = candidateOption?.deployments.find((option) => option.deployment.id === deploymentId);
  const selectedRoute = deploymentOption?.routes.find((route) => route.id === routeId);
  const formKey = candidateOption && deploymentOption && selectedRoute
    ? secureKey(candidateOption.target, deploymentOption.deployment.id, selectedRoute.id, text)
    : "";
  const preflightMatchesForm = Boolean(preflight && preflight.key === formKey);
  const runIsActive = Boolean(activeRun && activeStatuses.has(activeRun.status));
  const formLocked = loading || preflighting || starting || Boolean(pendingStart) || runIsActive || !current();
  const selectedInput: LabInput | null = text.trim()
    ? { capability: "rag.embedding", payload: { input: text, input_type: "raw" } }
    : null;
  const startReady = Boolean(preflightMatchesForm && preflight?.response.checks_passed
    && preflight.response.blockers.length === 0 && preflight.response.binding
    && !preflightProblem && !starting && !runIsActive && current());

  function invalidatePreflight() {
    preflightSequence.current += 1;
    setPreflight(null);
    setPreflightProblem(null);
    setStartProblem(null);
  }

  function changeCandidate(next: string) {
    invalidatePreflight();
    setText("");
    setCandidateId(next);
    setDeploymentId("");
    setRouteId("");
  }
  function changeDeployment(next: string) {
    invalidatePreflight();
    setText("");
    setDeploymentId(next);
    setRouteId("");
  }
  function changeRoute(next: string) {
    invalidatePreflight();
    setText("");
    setRouteId(next);
  }
  function changeText(next: string) {
    invalidatePreflight();
    setText(next);
  }

  async function checkRequest() {
    if (!current() || !candidateOption || !deploymentOption || !selectedRoute || !selectedInput || preflighting || runIsActive) return;
    const body: LabExecutionStartRequest = {
      target: candidateOption.target,
      input: selectedInput,
      contract_version: 1,
      limits,
      deployment_id: deploymentOption.deployment.id,
      experiment_route_id: selectedRoute.id,
    };
    if (new TextEncoder().encode(JSON.stringify(body)).length > MAX_REQUEST_BYTES) {
      setPreflightProblem({ code: "INPUT_LIMIT_EXCEEDED", message: "Het volledige verzoek overschrijdt de browserlimiet van 48 KiB. Verkort het voorbeeld.", blockers: [] });
      return;
    }
    const key = formKey;
    const sequence = ++preflightSequence.current;
    const session = operatorSessionVersion();
    setPreflighting(true);
    setPreflight(null);
    setPreflightProblem(null);
    setStartProblem(null);
    try {
      const response = await api.labPreflight({ target: body.target, input: body.input, contract_version: 1, limits: body.limits });
      if (!current() || sequence !== preflightSequence.current || session !== operatorSessionVersion()) return;
      const bindingMatches = response.binding !== null
        && response.binding.capability === "rag.embedding"
        && response.binding.contract_version === 1
        && response.binding.runtime_probe_id === candidateOption.candidate.runtime_probe_id
        && response.binding.compatibility_assessment_id === candidateOption.candidate.compatibility_assessment_id
        && response.binding.accelerator_id === deploymentOption.deployment.accelerator_id
        && response.binding.runtime_profile_fingerprint === candidateOption.profile.fingerprint
        && response.binding.approval_evidence_fingerprint === candidateOption.approval.evidence_fingerprint
        && response.binding.probe_environment_fingerprint === evidence.probes.find((probe) => probe.id === candidateOption.candidate.runtime_probe_id)?.environment_fingerprint
        && targetFacts.every(([field]) => response.binding?.[field] === candidateOption.target[field]);
      if (response.execution_started !== false || response.permission_granted !== false
        || (response.checks_passed && (!bindingMatches || response.blockers.length > 0))
        || (!response.checks_passed && response.blockers.length === 0)) {
        setPreflightProblem({ code: "PREFLIGHT_RESPONSE_MISMATCH", message: "Het serverantwoord bevestigde dit exacte doel en het begrensde verzoek niet. Vernieuw het bewijs voor je verdergaat.", blockers: [] });
        return;
      }
      setPreflight({ key, response });
    } catch (cause) {
      if (current() && sequence === preflightSequence.current && session === operatorSessionVersion()) setPreflightProblem(summarizeError(cause));
    } finally { if (current() && sequence === preflightSequence.current) setPreflighting(false); }
  }

  function updateRun(run: LabExecutionRunResponse) {
    runRevision.current += 1;
    setActiveRun(run);
    setLastConfirmedReadAt(new Date().toISOString());
    setRunIsStale(false);
    setRunProblem(null);
  }

  async function startRun() {
    if (startLock.current || !current()) return;
    let pending = pendingStart;
    if (!pending) {
      if (!startReady || !candidateOption || !deploymentOption || !selectedRoute || !selectedInput) return;
      const body: LabExecutionStartRequest = {
        target: candidateOption.target,
        input: selectedInput,
        contract_version: 1,
        limits,
        deployment_id: deploymentOption.deployment.id,
        experiment_route_id: selectedRoute.id,
      };
      try { pending = { body, idempotencyKey: randomIdempotencyKey() }; }
      catch {
        setStartProblem({ code: "IDEMPOTENCY_KEY_UNAVAILABLE", message: "Er kon geen veilige herpoging-sleutel gemaakt worden. Vernieuw de pagina en controleer het verzoek opnieuw.", blockers: [] });
        return;
      }
    }
    startLock.current = true;
    setStarting(true);
    setStartProblem(null);
    setPendingStart(pending);
    const session = operatorSessionVersion();
    try {
      const run = await api.startLabRun(pending.body, pending.idempotencyKey);
      if (!current() || session !== operatorSessionVersion()) return;
      const snapshotMatches = run.capability === "rag.embedding@1"
        && run.target_snapshot.deployment_id === pending.body.deployment_id
        && run.target_snapshot.experiment_route_id === pending.body.experiment_route_id
        && run.target_snapshot.candidate_id === pending.body.target.deployment_candidate_id
        && run.target_snapshot.artifact_set_id === pending.body.target.artifact_set_id
        && run.target_snapshot.runtime_profile_id === pending.body.target.runtime_profile_id
        && run.target_snapshot.compute_node_id === pending.body.target.compute_node_id
        && run.target_snapshot.execution_approval_id === pending.body.target.execution_approval_id;
      updateRun(run);
      setPendingStart(null);
      setText("");
      invalidatePreflight();
      if (!snapshotMatches) setStartProblem({ code: "LAB_RUN_TARGET_MISMATCH", message: "De momentopname van de aanvaarde run wijkt af van het gekozen verzoek. Bewaar deze run-ID voor nazicht en vernieuw het bewijs voor je een nieuwe run start.", blockers: [] });
    } catch (cause) {
      if (!current() || session !== operatorSessionVersion()) return;
      const problem = summarizeError(cause);
      setStartProblem(problem);
      if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500) setPendingStart(null);
    } finally { startLock.current = false; if (current()) setStarting(false); }
  }

  const refreshRun = useCallback(async () => {
    const runId = activeRun?.id;
    if (!runId || !current() || readLock.current) return;
    readLock.current = true;
    const revision = runRevision.current;
    setRefreshingRun(true);
    try {
      const latest = await api.labRun(runId);
      if (current() && latest.id === runId && revision === runRevision.current) updateRun(latest);
    } catch (cause) {
      if (current()) {
        setRunIsStale(true);
        setRunProblem(summarizeError(cause));
      }
    } finally { readLock.current = false; if (current()) setRefreshingRun(false); }
  }, [activeRun?.id, current]);

  useEffect(() => {
    if (!active || !current() || !activeRun || !activeStatuses.has(activeRun.status)) return undefined;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void refreshRun();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [active, activeRun?.id, activeRun?.status, current, refreshRun]);

  async function cancelRun() {
    if (cancelLock.current || !activeRun || !cancelableStatuses.has(activeRun.status) || !current()) return;
    cancelLock.current = true;
    setCancelling(true);
    setRunProblem(null);
    try {
      const response = await api.cancelLabRun(activeRun.id);
      if (current()) updateRun(response);
    } catch (cause) {
      if (current()) {
        setRunIsStale(true);
        setRunProblem(summarizeError(cause));
      }
    } finally { cancelLock.current = false; if (current()) setCancelling(false); }
  }

  return <div className="lab-execution-workspace">
    <section className="lab-execution-boundary panel" aria-labelledby="lab-execution-title">
      <div className="lab-execution-boundary-icon"><FlaskConical size={19} aria-hidden="true" /></div>
      <div><span className="eyebrow">Geïsoleerde LAB · rag.embedding@1</span><h2 id="lab-execution-title">Uitvoering door operator</h2>
        <p>Controleer één begrensd tekstvoorbeeld, bekijk de actuele blokkades en start het daarna bewust op een exacte LAB-kandidaat, experimentdeployment en actieve route.</p>
        <span className="benchmark-boundary-note"><ShieldCheck size={14} aria-hidden="true" /> Productieroutes en -verkeer blijven ongewijzigd. Er wordt niets gepromoveerd wanneer een run voltooid is.</span>
      </div>
    </section>

    {!canOperate ? <p className="benchmark-readonly" role="status">Een geverifieerde operator- of beheerderssessie is vereist om LAB-runs te controleren, te starten, te lezen of te annuleren.</p> : null}
    {loadProblem ? <ProblemNotice title="LAB-doelbewijs kon niet vernieuwd worden" problem={loadProblem} onRetry={() => void load()} retryLabel="Bewijs opnieuw laden" /> : null}
    {loading ? <div className="state-card" role="status"><span className="state-spinner" />Exacte LAB-kandidaten, goedkeuringen, deployments en routes laden…</div> : null}

    {canOperate ? <>
      <section className="benchmark-overview-grid" aria-label="Selectie van exacte LAB-kandidaat en route">
        <article className="panel lab-execution-target-card">
          <div className="panel-header"><div><span className="eyebrow">Geschikte LAB-kandidaat</span><h2>Kies het exacte doel</h2></div><Activity size={19} aria-hidden="true" /></div>
          <button type="button" className="lab-execution-refresh" disabled={loading || preflighting || starting || Boolean(pendingStart) || runIsActive} onClick={() => void load()}><RefreshCw size={14} aria-hidden="true" />LAB-bewijs vernieuwen</button>
          <fieldset disabled={formLocked}>
            <label>Embedding-kandidaat<select value={candidateId} onChange={(event) => changeCandidate(event.target.value)}>
              <option value="">Kies een LAB-klare kandidaat</option>{candidateOptions.map((option) => <option key={option.candidate.id} value={option.candidate.id}>{option.candidate.id} · {option.profile.name} · {option.node.display_name}</option>)}
            </select></label>
            <label>Experimentdeployment<select value={deploymentId} disabled={!candidateOption} onChange={(event) => changeDeployment(event.target.value)}>
              <option value="">Kies het experiment van de kandidaat</option>{candidateOption?.deployments.map(({ deployment }) => <option key={deployment.id} value={deployment.id}>{deployment.id} · {deployment.status}</option>)}
            </select></label>
            <label>Actieve experimentroute<select value={routeId} disabled={!deploymentOption} onChange={(event) => changeRoute(event.target.value)}>
              <option value="">Kies de bijbehorende actieve route</option>{deploymentOption?.routes.map((route) => <option key={route.id} value={route.id}>{route.route_key} · {route.purpose}</option>)}
            </select></label>
          </fieldset>
          {candidateOption ? <dl className="benchmark-facts">
            {targetFacts.map(([field, label]) => <Fact key={field} label={label} value={candidateOption.target[field]} />)}
            <Fact label="Status kandidaat" value="LAB-klaar · niet-productie" />
            {deploymentOption ? <Fact label="Capability-deployment" value={deploymentOption.deployment.id} /> : null}
            {selectedRoute ? <Fact label="Experimentroute" value={`${selectedRoute.route_key} · ${selectedRoute.id}`} /> : null}
          </dl> : <p>Alleen LAB-klare embeddingkandidaten met een actuele passende goedkeuring, afgeronde probe, online LAB-node, experimentdeployment als kandidaat en actieve exacte route worden aangeboden.</p>}
          {!loading && !candidateOptions.length ? <p className="benchmark-inline-warning">Geen enkele geschikte embeddingkandidaat heeft een actieve exacte experimentroute. Vernieuw het bewijs nadat je de Runtime- en LAB-instelling hebt bekeken.</p> : null}
        </article>

        <article className="panel lab-execution-input-card">
          <div className="panel-header"><div><span className="eyebrow">Begrensde invoer · alleen in geheugen</span><h2>Tekstvoorbeeld controleren</h2></div><ShieldCheck size={19} aria-hidden="true" /></div>
          <p>Voer één tekstvoorbeeld in, maximaal 8.192 tekens. De browser bewaart het alleen in dit actieve formulier; nadat de server de aanvaarding bevestigt, wordt het formulier leeggemaakt. De server houdt een kortlevende uitvoerpayload bij en geeft geredigeerde metadata terug.</p>
          <label>Embeddingtekst<textarea aria-label="Embeddingtekst" value={text} maxLength={MAX_TEXT_CHARACTERS} rows={5} disabled={formLocked || !selectedRoute}
            onChange={(event) => changeText(event.target.value)} placeholder="Voer een klein, niet-gevoelig voorbeeld in" /></label>
          <small>{formatNumber(text.length)} / {formatNumber(MAX_TEXT_CHARACTERS)} tekens · run van 60 seconden · wachtrij van 10 seconden · één gelijktijdig verzoek · invoer 5 minuten bewaard</small>
          {preflightMatchesForm && preflight?.response ? <p className="lab-execution-check-summary" role="status">Preflight-invoerdigest {preflight.response.input_summary.sha256} · {formatNumber(preflight.response.input_summary.encoded_bytes)} gecodeerde bytes</p> : null}
          <button type="button" className="benchmark-primary-action" disabled={formLocked || !selectedRoute || !selectedInput} onClick={() => void checkRequest()}>
            <ShieldCheck size={14} aria-hidden="true" />{preflighting ? "Actueel bewijs controleren…" : "Gereedheid van verzoek controleren"}
          </button>
          {preflightProblem ? <ProblemNotice title="Preflight kon niet bevestigd worden" problem={preflightProblem} /> : null}
          {preflightMatchesForm && preflight ? <section className="lab-execution-preflight-result" aria-label="Resultaat van uitvoeringspreflight" aria-live="polite">
            <h3>{preflight.response.checks_passed ? "Momentopnamecontroles geslaagd" : "Verzoek geblokkeerd"}</h3>
            <p>Er is geen inferentie uitgevoerd en deze controle verleent geen uitvoeringsrechten. Het run-endpoint herhaalt de toelating tegen het actuele doel.</p>
            {preflight.response.blockers.length ? <ul>{preflight.response.blockers.map((code) => <li key={code}>{blockerCopy(code)} <code>{/^[A-Z_]{1,80}$/.test(code) ? code : "UNKNOWN_BLOCKER"}</code></li>)}</ul> : null}
            <dl className="benchmark-facts">
              <Fact label="Invoer-SHA-256" value={preflight.response.input_summary.sha256} />
              <Fact label="Aantal invoeritems" value={preflight.response.input_summary.item_count} />
              <Fact label="Gecodeerde bytes" value={preflight.response.input_summary.encoded_bytes} />
              <Fact label="Toestemming verleend" value={preflight.response.permission_granted ? "Ja" : "Nee"} />
            </dl>
          </section> : null}
        </article>
      </section>

      <section className="benchmark-start-panel panel" aria-labelledby="lab-execution-start-title">
        <div><span className="eyebrow">Expliciete operatoractie</span><h2 id="lab-execution-start-title">Eén begrensde run starten</h2>
          <p>Starten maakt een run aan die aan jouw sessie gebonden is. De invoer verloopt na vijf minuten. De server controleert de exacte deployment en route opnieuw voor de run naar de worker gaat.</p>
        </div>
        <button type="button" className="benchmark-primary-action" disabled={(!pendingStart && !startReady) || starting || !current()} onClick={() => void startRun()}>
          <FlaskConical size={15} aria-hidden="true" />{starting ? "LAB-run starten…" : pendingStart ? "Zelfde startverzoek opnieuw proberen" : "Embeddingrun starten"}
        </button>
        {pendingStart ? <small role="status">De uitkomst van de POST is onzeker. Opnieuw proberen verstuurt hetzelfde verzoek met dezelfde idempotentiesleutel; de server geeft de bestaande run terug als die al aanvaard was.</small> : null}
        {startProblem ? <ProblemNotice title={startProblem.code === "LAB_RUN_TARGET_MISMATCH" ? "Run aanvaard met afwijkend doel" : pendingStart ? "Aanvaarding van de run is niet bevestigd" : "Run kon niet gestart worden"} problem={startProblem} /> : null}
        {runIsActive ? <small>Er is nog een LAB-run actief. Wacht op een eindstatus voor je een nieuwe run start.</small> : null}
      </section>

      {activeRun ? <article className="panel benchmark-detail" aria-label="Status en resultaten van LAB-run" aria-live="polite">
        <RunDetail run={activeRun} refreshing={refreshingRun} cancelling={cancelling} stale={runIsStale}
          lastConfirmedReadAt={lastConfirmedReadAt} problem={runProblem} onRefresh={() => void refreshRun()} onCancel={() => void cancelRun()} />
      </article> : null}
    </> : null}
  </div>;
}

function ProblemNotice({ title, problem, onRetry, retryLabel }: { title: string; problem: Problem; onRetry?: () => void; retryLabel?: string }) {
  return <div className="error-banner" role="alert"><strong>{title}</strong><span>{problem.message}</span>
    <code>{problem.code}{problem.status ? ` · HTTP ${problem.status}` : ""}{problem.correlationId ? ` · correlatie ${problem.correlationId}` : ""}</code>
    {problem.blockers.length ? <ul>{problem.blockers.map((code) => <li key={code}>{blockerCopy(code)} <code>{code}</code></li>)}</ul> : null}
    {onRetry ? <button type="button" onClick={onRetry}>{retryLabel ?? "Opnieuw proberen"}</button> : null}
  </div>;
}

function Fact({ label, value }: { label: string; value: string | number }) {
  return <div><dt>{label}</dt><dd>{value}</dd></div>;
}

function RunDetail({ run, refreshing, cancelling, stale, lastConfirmedReadAt, problem, onRefresh, onCancel }: {
  run: LabExecutionRunResponse;
  refreshing: boolean;
  cancelling: boolean;
  stale: boolean;
  lastConfirmedReadAt: string | null;
  problem: Problem | null;
  onRefresh: () => void;
  onCancel: () => void;
}) {
  const snapshot = run.target_snapshot;
  const output = isObject(run.output_metadata) ? run.output_metadata : {};
  const observation = isObject(run.worker_observations) ? run.worker_observations : {};
  const workerMetrics = isObject(observation.metrics) ? observation.metrics : {};
  const targetMatched = observation.device_matches_target === true;
  const canCancel = cancelableStatuses.has(run.status);
  return <div className="benchmark-run-detail">
    <header className="benchmark-run-detail-header">
      <div><span className="eyebrow">{run.capability} · Operatorgebonden</span><h2>Runstatus en resultaat</h2><code>{run.id}</code></div>
      <div className="lab-execution-run-actions"><span className={`status-chip ${statusClass(run.status)}`}>{statusLabel[run.status]}</span>
        <button type="button" aria-label="LAB-runstatus vernieuwen" disabled={refreshing} onClick={onRefresh}><RefreshCw size={14} aria-hidden="true" />{refreshing ? "Vernieuwen…" : "Vernieuwen"}</button>
      </div>
    </header>
    <p className="lab-execution-status-copy" role="status">{statusCopy[run.status]}{lastConfirmedReadAt ? ` Laatst bevestigd ${dateTime(lastConfirmedReadAt)}.` : ""}</p>
    {stale && problem ? <ProblemNotice title="Laatst bevestigde runstatus wordt getoond" problem={problem} /> : null}
    {activeStatuses.has(run.status) ? <progress className="lab-execution-progress" aria-label="LAB-run is actief" /> : null}
    {activeStatuses.has(run.status) ? <p className="lab-execution-evidence-note">De voortgang wordt gemeld als levenscyclusstatus. Het run-endpoint levert geen numerieke werkteller.</p> : null}
    {canCancel ? <button type="button" className="danger benchmark-cancel" disabled={cancelling} onClick={onCancel}><Ban size={14} aria-hidden="true" />{cancelling ? "Annulering aanvragen…" : "Run annuleren"}</button> : null}
    {run.status === "cancel_requested" ? <p className="benchmark-inline-warning">De run blijft actief tot de worker een veilig punt bereikt en de annulering bevestigt.</p> : null}
    {run.failure_code ? <p className="benchmark-inline-error" role="alert"><strong>Foutcode</strong><code>{run.failure_code}</code></p> : null}
    {run.cancellation_acknowledged_at ? <p className="lab-execution-status-copy">Annulering bevestigd om {dateTime(run.cancellation_acknowledged_at)}.</p> : null}

    <section aria-labelledby="lab-execution-output-title"><div className="benchmark-section-heading"><span className="eyebrow">Geredigeerd resultaat</span><h3 id="lab-execution-output-title">Uitvoermetadata</h3></div>
      <div className="benchmark-metric-grid">
        <Metric label="Uitvoertype" value={typeof output.type === "string" ? output.type : "Onbekend"} />
        <Metric label="Vectordimensie" value={finite(output.dimension) ? String(output.dimension) : "Onbekend"} />
        <Metric label="Aantal uitvoeritems" value={finite(output.item_count) ? String(output.item_count) : "Onbekend"} />
        <Metric label="Embeddingruimte" value={typeof output.embedding_space_id === "string" ? output.embedding_space_id : "Onbekend"} />
        <Metric label="Uitvoer-SHA-256" value={typeof output.sha256 === "string" ? output.sha256 : "Onbekend"} />
        <Metric label="Inhoud gelogd" value={output.content_logged === false ? "Nee" : output.content_logged === true ? "Ja" : "Onbekend"} />
      </div>
    </section>

    <section aria-labelledby="lab-execution-timing-title"><div className="benchmark-section-heading"><span className="eyebrow">Servertijdstempels</span><h3 id="lab-execution-timing-title">Tijdsverloop</h3></div>
      <div className="benchmark-metric-grid">
        <Metric label="Aanvaard op" value={dateTime(run.created_at)} />
        <Metric label="Aanroep gestart" value={dateTime(run.started_at)} />
        <Metric label="Voltooid op" value={dateTime(run.finished_at)} />
        <Metric label="Van aanvaarding tot einde" value={run.finished_at ? duration(run.created_at, run.finished_at) : "Onbekend"} />
        <Metric label="Wachttijd in gateway" value="Onbekend" />
        <Metric label="Laadtijd van model" value="Onbekend" />
        <Metric label="Inferentietijd" value="Onbekend" />
        <Metric label="Invoer verloopt op" value={dateTime(run.input_payload_expires_at)} />
      </div>
      <p className="lab-execution-evidence-note">Het huidige runantwoord bevat tijdstempels maar geen aparte timing voor gatewaywachtrij, modelladen of inferentie. Die waarden blijven onbekend.</p>
    </section>

    <section aria-labelledby="lab-execution-gpu-title"><div className="benchmark-section-heading"><span className="eyebrow">Toegestane workerwaarneming</span><h3 id="lab-execution-gpu-title">GPU-waarnemingen</h3></div>
      <div className="benchmark-metric-grid">
        <Metric label="Beschikbaarheid waarneming" value={typeof observation.availability === "string" ? observation.availability.toUpperCase() : "Onbekend"} />
        <Metric label="Bron van worker" value={typeof observation.source === "string" ? observation.source : "Onbekend"} />
        <Metric label="GPU-UUID gemeld door worker" value={typeof workerMetrics.gpu_uuid === "string" ? workerMetrics.gpu_uuid : "Onbekend"} />
        <Metric label="Overeenkomst met gekozen accelerator" value={observation.device_matches_target === true ? "Ja" : observation.device_matches_target === false ? "Nee" : "Onbekend"} />
        <Metric label="Gebruikt VRAM" value={targetMatched ? bytes(workerMetrics.used_vram_bytes) : "Onbekend"} />
        <Metric label="VRAM van workerproces" value={targetMatched ? bytes(workerMetrics.process_used_vram_bytes) : "Onbekend"} />
        <Metric label="Vrij VRAM" value={targetMatched ? bytes(workerMetrics.free_vram_bytes) : "Onbekend"} />
        <Metric label="GPU-gebruik" value={targetMatched ? metric(workerMetrics.gpu_utilization_percent, "%") : "Onbekend"} />
        <Metric label="Temperatuur" value={targetMatched ? metric(workerMetrics.temperature_c, " °C") : "Onbekend"} />
        <Metric label="Stroomverbruik" value={targetMatched ? metric(workerMetrics.power_draw_w, " W") : "Onbekend"} />
      </div>
      {!targetMatched ? <p className="lab-execution-evidence-note">GPU-metingen worden alleen getoond wanneer de worker bevestigt dat het waargenomen toestel overeenkomt met de gekozen accelerator.</p> : null}
    </section>

    <details className="benchmark-provenance"><summary>Exact doel van de run en invoersamenvatting</summary>
      <dl className="benchmark-facts">
        <Fact label="Kandidaat" value={snapshotString(snapshot, "candidate_id")} />
        <Fact label="Capability-deployment" value={snapshotString(snapshot, "deployment_id")} />
        <Fact label="Experimentroute" value={snapshotString(snapshot, "experiment_route_id")} />
        <Fact label="Artifactset" value={snapshotString(snapshot, "artifact_set_id")} />
        <Fact label="Runtimeprofiel" value={snapshotString(snapshot, "runtime_profile_id")} />
        <Fact label="Rekennode" value={snapshotString(snapshot, "compute_node_id")} />
        <Fact label="Uitvoeringsgoedkeuring" value={snapshotString(snapshot, "execution_approval_id")} />
        <Fact label="Invoer-SHA-256" value={run.input_summary.sha256} />
        <Fact label="Aantal invoeritems" value={run.input_summary.item_count} />
        <Fact label="Gecodeerde invoerbytes" value={run.input_summary.encoded_bytes} />
        <Fact label="Bewaartermijn invoer" value={`${run.retention_seconds} seconden`} />
      </dl>
    </details>
    {run.status === "completed" ? <p className="lab-execution-evidence-note">Voltooiing registreert alleen LAB-bewijs. Beoordeel het apart in de beheerde levenscyclusflow. De productieroutering is niet gewijzigd.</p> : null}
  </div>;
}

function snapshotString(snapshot: Record<string, unknown>, key: string): string {
  return typeof snapshot[key] === "string" ? snapshot[key] as string : "Onbekend";
}

function Metric({ label, value }: { label: string; value: string }) {
  return <article className="benchmark-metric-card"><span>{label}</span><strong>{value}</strong></article>;
}
