import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, Ban, FlaskConical, RefreshCw, ShieldCheck } from "lucide-react";
import { api, ApiError, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import type { OperatorIdentity } from "../lib/api";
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
  ["deployment_candidate_id", "LAB candidate"], ["artifact_set_id", "Artifact set"],
  ["runtime_profile_id", "Runtime profile"], ["compute_node_id", "Compute node"],
  ["execution_approval_id", "LAB execution approval"],
];
const blockerDescriptions: Record<string, string> = {
  INPUT_LIMIT_EXCEEDED: "The text exceeds a configured item or character limit. Shorten the sample.",
  PAYLOAD_LIMIT_EXCEEDED: "The encoded request exceeds the configured gateway limit. Shorten the sample.",
  CAPABILITY_CONTRACT_UNAVAILABLE: "The rag.embedding@1 contract is unavailable in this server configuration.",
  CANDIDATE_NOT_FOUND: "The selected candidate no longer exists. Refresh Lab evidence.",
  CANDIDATE_NOT_LAB_READY: "The candidate is no longer eligible for LAB execution.",
  TARGET_IDENTITY_MISMATCH: "The selected artifact, profile or node no longer matches the candidate.",
  EVIDENCE_MISSING: "Required candidate, profile, node, probe or approval evidence is missing.",
  EVIDENCE_IDENTITY_MISMATCH: "The reviewed evidence belongs to a different exact target.",
  CAPABILITY_PROFILE_MISMATCH: "The selected runtime profile does not support text embeddings.",
  RUNTIME_POLICY_UNSUPPORTED: "LAB execution requires offline runtime execution with remote code disabled.",
  NODE_NOT_READY: "The compute node is no longer online, enabled and LAB eligible.",
  ASSESSMENT_STALE_OR_BLOCKED: "Compatibility evidence is stale or has unresolved blockers. Review Runtime evidence.",
  LAB_APPROVAL_STALE: "The exact LAB approval expired, was revoked or no longer matches current evidence.",
  ARTIFACT_EVIDENCE_MISSING: "Current artifact evidence is unavailable.",
  PROBE_NOT_COMPLETED: "A successfully completed probe for this exact target is required.",
  PROBE_OUTPUT_INVALID: "The completed probe does not establish the embedding output contract.",
  PROBED_ACCELERATOR_MISSING: "The accelerator used by the probe is no longer available on this node.",
};
const apiErrorDescriptions: Record<string, string> = {
  LAB_TARGET_NOT_FOUND: "The selected LAB deployment is no longer available. Refresh evidence.",
  LAB_TARGET_MISMATCH: "The deployment identity no longer matches the selected candidate.",
  LAB_TARGET_NOT_ROUTABLE: "The exact experiment deployment or its active route changed. Refresh evidence.",
  LAB_TARGET_CHANGED: "The selected target changed after acceptance. Review current evidence before starting another run.",
  LAB_TARGET_EVIDENCE_MISSING: "Required deployment or accelerator evidence is unavailable.",
  LAB_APPROVAL_STALE: "The exact LAB approval is stale or missing. Review the approval and refresh evidence.",
  LAB_ADMISSION_BLOCKED: "The server's final admission check found a blocker. Review the reported reasons.",
  LAB_INPUT_NOT_SUPPORTED: "This operator execution endpoint supports text embeddings only.",
  LAB_IDEMPOTENCY_CONFLICT: "This retry key is already bound to a different request. Refresh and check the target again.",
  LAB_IDEMPOTENCY_KEY_INVALID: "The retry key was rejected. Retry with a new preflight after refreshing.",
  LAB_RUN_NOT_FOUND: "This run is no longer available to the current operator session.",
  REQUEST_PAYLOAD_EXPIRED: "The short-lived input payload expired before execution completed.",
  REQUEST_TIMEOUT: "The run exceeded its bounded queue or execution time.",
  LAB_WORKER_LEASE_STALE: "The worker stopped reporting before completion. The run was interrupted.",
};
const statusCopy: Record<LabExecutionRunResponse["status"], string> = {
  accepted: "The server accepted the run. Scheduler admission is pending.",
  preparing: "The selected model is being prepared on its LAB node.",
  queued: "The run is queued for its selected LAB deployment.",
  running: "The worker is executing the bounded text embedding request.",
  cancel_requested: "Cancellation is requested. The worker will confirm it at a safe boundary.",
  completed: "The bounded run completed.",
  failed: "The bounded run failed. Review its typed failure code.",
  cancelled: "The worker confirmed cancellation.",
  interrupted: "The run was interrupted before completion.",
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
      message: apiErrorDescriptions[code] ?? `The LAB service returned HTTP ${cause.status}. Use the error code and correlation ID when reviewing logs.`,
      status: cause.status,
      correlationId: cause.correlationId,
      blockers,
    };
  }
  return {
    code: "NETWORK_OUTCOME_UNKNOWN",
    message: "No confirmed response was received. Check the session and connection before retrying.",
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
function bytes(value: unknown): string { return finite(value) && value >= 0 ? `${(value / 1024 ** 3).toFixed(2)} GiB` : "UNKNOWN"; }
function metric(value: unknown, suffix = ""): string { return finite(value) ? `${value.toFixed(1)}${suffix}` : "UNKNOWN"; }
function dateTime(value: string | null | undefined): string {
  if (!value || !Number.isFinite(Date.parse(value))) return "UNKNOWN";
  return new Date(value).toLocaleString();
}
function duration(start: string, end: string): string {
  const from = Date.parse(start);
  const to = Date.parse(end);
  return Number.isFinite(from) && Number.isFinite(to) && to >= from ? `${(to - from).toFixed(0)} ms` : "UNKNOWN";
}
function statusClass(value: string): string { return value.toLowerCase().replaceAll("_", "-"); }
function blockerCopy(code: string): string { return blockerDescriptions[code] ?? "The server reported an unresolved blocker. Review current LAB evidence before retrying."; }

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
      setPreflightProblem({ code: "INPUT_LIMIT_EXCEEDED", message: "The complete request exceeds the 48 KiB browser limit. Shorten the sample.", blockers: [] });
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
        setPreflightProblem({ code: "PREFLIGHT_RESPONSE_MISMATCH", message: "The server response did not confirm this exact target and bounded request. Refresh evidence before continuing.", blockers: [] });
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
        setStartProblem({ code: "IDEMPOTENCY_KEY_UNAVAILABLE", message: "A secure retry key could not be created. Refresh the page and check the request again.", blockers: [] });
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
      if (!snapshotMatches) setStartProblem({ code: "LAB_RUN_TARGET_MISMATCH", message: "The accepted run snapshot differs from the selected request. Keep this run ID for review and refresh the evidence before another run.", blockers: [] });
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
      <div><span className="eyebrow">ISOLATED LAB · RAG.EMBEDDING@1</span><h2 id="lab-execution-title">Operator execution</h2>
        <p>Check one bounded text sample, review current blockers, then deliberately start it against an exact LAB candidate, experiment deployment and active route.</p>
        <span className="benchmark-boundary-note"><ShieldCheck size={14} aria-hidden="true" /> Production routes and traffic are not changed. Nothing is promoted when a run completes.</span>
      </div>
    </section>

    {!canOperate ? <p className="benchmark-readonly" role="status">A verified operator or administrator session is required to check, start, read or cancel LAB runs.</p> : null}
    {loadProblem ? <ProblemNotice title="LAB target evidence could not be refreshed" problem={loadProblem} onRetry={() => void load()} retryLabel="Retry evidence load" /> : null}
    {loading ? <div className="state-card" role="status"><span className="state-spinner" />Loading exact LAB candidates, approvals, deployments and routes…</div> : null}

    {canOperate ? <>
      <section className="benchmark-overview-grid" aria-label="Exact LAB candidate and route selection">
        <article className="panel lab-execution-target-card">
          <div className="panel-header"><div><span className="eyebrow">ELIGIBLE LAB CANDIDATE</span><h2>Choose the exact target</h2></div><Activity size={19} aria-hidden="true" /></div>
          <button type="button" className="lab-execution-refresh" disabled={loading || preflighting || starting || Boolean(pendingStart) || runIsActive} onClick={() => void load()}><RefreshCw size={14} aria-hidden="true" />Refresh LAB evidence</button>
          <fieldset disabled={formLocked}>
            <label>Embedding candidate<select value={candidateId} onChange={(event) => changeCandidate(event.target.value)}>
              <option value="">Select a LAB-ready candidate</option>{candidateOptions.map((option) => <option key={option.candidate.id} value={option.candidate.id}>{option.candidate.id} · {option.profile.name} · {option.node.display_name}</option>)}
            </select></label>
            <label>Experiment deployment<select value={deploymentId} disabled={!candidateOption} onChange={(event) => changeDeployment(event.target.value)}>
              <option value="">Select the candidate experiment</option>{candidateOption?.deployments.map(({ deployment }) => <option key={deployment.id} value={deployment.id}>{deployment.id} · {deployment.status}</option>)}
            </select></label>
            <label>Active experiment route<select value={routeId} disabled={!deploymentOption} onChange={(event) => changeRoute(event.target.value)}>
              <option value="">Select the matching active route</option>{deploymentOption?.routes.map((route) => <option key={route.id} value={route.id}>{route.route_key} · {route.purpose}</option>)}
            </select></label>
          </fieldset>
          {candidateOption ? <dl className="benchmark-facts">
            {targetFacts.map(([field, label]) => <Fact key={field} label={label} value={candidateOption.target[field]} />)}
            <Fact label="Candidate state" value="LAB ready · non-production" />
            {deploymentOption ? <Fact label="Capability deployment" value={deploymentOption.deployment.id} /> : null}
            {selectedRoute ? <Fact label="Experiment route" value={`${selectedRoute.route_key} · ${selectedRoute.id}`} /> : null}
          </dl> : <p>Only LAB-ready embedding candidates with a current matching approval, completed probe, online LAB node, candidate experiment deployment and active exact route are offered.</p>}
          {!loading && !candidateOptions.length ? <p className="benchmark-inline-warning">No eligible embedding candidate has an active exact experiment route. Refresh evidence after reviewing Runtime and LAB setup.</p> : null}
        </article>

        <article className="panel lab-execution-input-card">
          <div className="panel-header"><div><span className="eyebrow">BOUNDED INPUT · MEMORY ONLY</span><h2>Check a text sample</h2></div><ShieldCheck size={19} aria-hidden="true" /></div>
          <p>Enter one text sample, up to 8,192 characters. The browser holds it only in this active form; after the server confirms acceptance, the form clears. The server keeps a short-lived execution payload and returns redacted metadata.</p>
          <label>Embedding text<textarea aria-label="Embedding text" value={text} maxLength={MAX_TEXT_CHARACTERS} rows={5} disabled={formLocked || !selectedRoute}
            onChange={(event) => changeText(event.target.value)} placeholder="Enter a small, non-sensitive sample" /></label>
          <small>{text.length.toLocaleString()} / {MAX_TEXT_CHARACTERS.toLocaleString()} characters · 60-second run · 10-second queue · one concurrent request · 5-minute input retention</small>
          {preflightMatchesForm && preflight?.response ? <p className="lab-execution-check-summary" role="status">Preflight input digest {preflight.response.input_summary.sha256} · {preflight.response.input_summary.encoded_bytes.toLocaleString()} encoded bytes</p> : null}
          <button type="button" className="benchmark-primary-action" disabled={formLocked || !selectedRoute || !selectedInput} onClick={() => void checkRequest()}>
            <ShieldCheck size={14} aria-hidden="true" />{preflighting ? "Checking current evidence…" : "Check request readiness"}
          </button>
          {preflightProblem ? <ProblemNotice title="Preflight could not be confirmed" problem={preflightProblem} /> : null}
          {preflightMatchesForm && preflight ? <section className="lab-execution-preflight-result" aria-label="Execution preflight result" aria-live="polite">
            <h3>{preflight.response.checks_passed ? "Snapshot checks passed" : "Request blocked"}</h3>
            <p>No inference ran and no execution permission was granted by this check. The run endpoint repeats admission against the current target.</p>
            {preflight.response.blockers.length ? <ul>{preflight.response.blockers.map((code) => <li key={code}>{blockerCopy(code)} <code>{/^[A-Z_]{1,80}$/.test(code) ? code : "UNKNOWN_BLOCKER"}</code></li>)}</ul> : null}
            <dl className="benchmark-facts">
              <Fact label="Input SHA-256" value={preflight.response.input_summary.sha256} />
              <Fact label="Input count" value={preflight.response.input_summary.item_count} />
              <Fact label="Encoded bytes" value={preflight.response.input_summary.encoded_bytes} />
              <Fact label="Permission granted" value={preflight.response.permission_granted ? "Yes" : "No"} />
            </dl>
          </section> : null}
        </article>
      </section>

      <section className="benchmark-start-panel panel" aria-labelledby="lab-execution-start-title">
        <div><span className="eyebrow">EXPLICIT OPERATOR ACTION</span><h2 id="lab-execution-start-title">Start one bounded run</h2>
          <p>Starting creates an actor-scoped run. Input expires after five minutes. The exact deployment and route are checked again by the server before worker dispatch.</p>
        </div>
        <button type="button" className="benchmark-primary-action" disabled={(!pendingStart && !startReady) || starting || !current()} onClick={() => void startRun()}>
          <FlaskConical size={15} aria-hidden="true" />{starting ? "Starting LAB run…" : pendingStart ? "Retry same start request" : "Start embedding run"}
        </button>
        {pendingStart ? <small role="status">The POST outcome is uncertain. Retry sends the same request with the same idempotency key; the server will return the existing run if it was already accepted.</small> : null}
        {startProblem ? <ProblemNotice title={startProblem.code === "LAB_RUN_TARGET_MISMATCH" ? "Run accepted with a target mismatch" : pendingStart ? "Run acceptance was not confirmed" : "Run could not be started"} problem={startProblem} /> : null}
        {runIsActive ? <small>A LAB run is still active. Wait for a terminal status before starting another run.</small> : null}
      </section>

      {activeRun ? <article className="panel benchmark-detail" aria-label="LAB run status and results" aria-live="polite">
        <RunDetail run={activeRun} refreshing={refreshingRun} cancelling={cancelling} stale={runIsStale}
          lastConfirmedReadAt={lastConfirmedReadAt} problem={runProblem} onRefresh={() => void refreshRun()} onCancel={() => void cancelRun()} />
      </article> : null}
    </> : null}
  </div>;
}

function ProblemNotice({ title, problem, onRetry, retryLabel }: { title: string; problem: Problem; onRetry?: () => void; retryLabel?: string }) {
  return <div className="error-banner" role="alert"><strong>{title}</strong><span>{problem.message}</span>
    <code>{problem.code}{problem.status ? ` · HTTP ${problem.status}` : ""}{problem.correlationId ? ` · correlation ${problem.correlationId}` : ""}</code>
    {problem.blockers.length ? <ul>{problem.blockers.map((code) => <li key={code}>{blockerCopy(code)} <code>{code}</code></li>)}</ul> : null}
    {onRetry ? <button type="button" onClick={onRetry}>{retryLabel ?? "Retry"}</button> : null}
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
      <div><span className="eyebrow">{run.capability} · OPERATOR-SCOPED</span><h2>Run status and result</h2><code>{run.id}</code></div>
      <div className="lab-execution-run-actions"><span className={`status-chip ${statusClass(run.status)}`}>{run.status.replaceAll("_", " ")}</span>
        <button type="button" aria-label="Refresh LAB run status" disabled={refreshing} onClick={onRefresh}><RefreshCw size={14} aria-hidden="true" />{refreshing ? "Refreshing…" : "Refresh"}</button>
      </div>
    </header>
    <p className="lab-execution-status-copy" role="status">{statusCopy[run.status]}{lastConfirmedReadAt ? ` Last confirmed ${dateTime(lastConfirmedReadAt)}.` : ""}</p>
    {stale && problem ? <ProblemNotice title="Showing the last confirmed run status" problem={problem} /> : null}
    {activeStatuses.has(run.status) ? <progress className="lab-execution-progress" aria-label="LAB run is active" /> : null}
    {activeStatuses.has(run.status) ? <p className="lab-execution-evidence-note">Progress is reported as lifecycle status. The run endpoint does not provide a numeric work counter.</p> : null}
    {canCancel ? <button type="button" className="danger benchmark-cancel" disabled={cancelling} onClick={onCancel}><Ban size={14} aria-hidden="true" />{cancelling ? "Requesting cancellation…" : "Cancel run"}</button> : null}
    {run.status === "cancel_requested" ? <p className="benchmark-inline-warning">The run remains active until the worker reaches a safe boundary and acknowledges cancellation.</p> : null}
    {run.failure_code ? <p className="benchmark-inline-error" role="alert"><strong>Failure code</strong><code>{run.failure_code}</code></p> : null}
    {run.cancellation_acknowledged_at ? <p className="lab-execution-status-copy">Cancellation acknowledged at {dateTime(run.cancellation_acknowledged_at)}.</p> : null}

    <section aria-labelledby="lab-execution-output-title"><div className="benchmark-section-heading"><span className="eyebrow">REDACTED RESULT</span><h3 id="lab-execution-output-title">Output metadata</h3></div>
      <div className="benchmark-metric-grid">
        <Metric label="Output type" value={typeof output.type === "string" ? output.type : "UNKNOWN"} />
        <Metric label="Vector dimension" value={finite(output.dimension) ? String(output.dimension) : "UNKNOWN"} />
        <Metric label="Output item count" value={finite(output.item_count) ? String(output.item_count) : "UNKNOWN"} />
        <Metric label="Embedding space" value={typeof output.embedding_space_id === "string" ? output.embedding_space_id : "UNKNOWN"} />
        <Metric label="Output SHA-256" value={typeof output.sha256 === "string" ? output.sha256 : "UNKNOWN"} />
        <Metric label="Content logged" value={output.content_logged === false ? "No" : output.content_logged === true ? "Yes" : "UNKNOWN"} />
      </div>
    </section>

    <section aria-labelledby="lab-execution-timing-title"><div className="benchmark-section-heading"><span className="eyebrow">SERVER TIMESTAMPS</span><h3 id="lab-execution-timing-title">Timing</h3></div>
      <div className="benchmark-metric-grid">
        <Metric label="Accepted at" value={dateTime(run.created_at)} />
        <Metric label="Invocation started" value={dateTime(run.started_at)} />
        <Metric label="Finished at" value={dateTime(run.finished_at)} />
        <Metric label="Accepted to finish" value={run.finished_at ? duration(run.created_at, run.finished_at) : "UNKNOWN"} />
        <Metric label="Gateway queue time" value="UNKNOWN" />
        <Metric label="Model load time" value="UNKNOWN" />
        <Metric label="Inference time" value="UNKNOWN" />
        <Metric label="Input expires at" value={dateTime(run.input_payload_expires_at)} />
      </div>
      <p className="lab-execution-evidence-note">The current run response provides timestamps but does not expose separate Gateway queue, model-load or inference timings. Those values stay UNKNOWN.</p>
    </section>

    <section aria-labelledby="lab-execution-gpu-title"><div className="benchmark-section-heading"><span className="eyebrow">ALLOWLISTED WORKER OBSERVATION</span><h3 id="lab-execution-gpu-title">GPU observations</h3></div>
      <div className="benchmark-metric-grid">
        <Metric label="Observation availability" value={typeof observation.availability === "string" ? observation.availability.toUpperCase() : "UNKNOWN"} />
        <Metric label="Worker source" value={typeof observation.source === "string" ? observation.source : "UNKNOWN"} />
        <Metric label="Worker-reported GPU UUID" value={typeof workerMetrics.gpu_uuid === "string" ? workerMetrics.gpu_uuid : "UNKNOWN"} />
        <Metric label="Selected accelerator match" value={observation.device_matches_target === true ? "Yes" : observation.device_matches_target === false ? "No" : "UNKNOWN"} />
        <Metric label="Used VRAM" value={targetMatched ? bytes(workerMetrics.used_vram_bytes) : "UNKNOWN"} />
        <Metric label="Worker process VRAM" value={targetMatched ? bytes(workerMetrics.process_used_vram_bytes) : "UNKNOWN"} />
        <Metric label="Free VRAM" value={targetMatched ? bytes(workerMetrics.free_vram_bytes) : "UNKNOWN"} />
        <Metric label="GPU utilization" value={targetMatched ? metric(workerMetrics.gpu_utilization_percent, "%") : "UNKNOWN"} />
        <Metric label="Temperature" value={targetMatched ? metric(workerMetrics.temperature_c, " °C") : "UNKNOWN"} />
        <Metric label="Power draw" value={targetMatched ? metric(workerMetrics.power_draw_w, " W") : "UNKNOWN"} />
      </div>
      {!targetMatched ? <p className="lab-execution-evidence-note">GPU measurements are shown only when the worker confirms that the observed device matches the selected accelerator.</p> : null}
    </section>

    <details className="benchmark-provenance"><summary>Exact run target and input summary</summary>
      <dl className="benchmark-facts">
        <Fact label="Candidate" value={snapshotString(snapshot, "candidate_id")} />
        <Fact label="Capability deployment" value={snapshotString(snapshot, "deployment_id")} />
        <Fact label="Experiment route" value={snapshotString(snapshot, "experiment_route_id")} />
        <Fact label="Artifact set" value={snapshotString(snapshot, "artifact_set_id")} />
        <Fact label="Runtime profile" value={snapshotString(snapshot, "runtime_profile_id")} />
        <Fact label="Compute node" value={snapshotString(snapshot, "compute_node_id")} />
        <Fact label="Execution approval" value={snapshotString(snapshot, "execution_approval_id")} />
        <Fact label="Input SHA-256" value={run.input_summary.sha256} />
        <Fact label="Input count" value={run.input_summary.item_count} />
        <Fact label="Encoded input bytes" value={run.input_summary.encoded_bytes} />
        <Fact label="Input retention" value={`${run.retention_seconds} seconds`} />
      </dl>
    </details>
    {run.status === "completed" ? <p className="lab-execution-evidence-note">Completion records LAB evidence only. Review it separately in the governed lifecycle flow. Production routing was not changed.</p> : null}
  </div>;
}

function snapshotString(snapshot: Record<string, unknown>, key: string): string {
  return typeof snapshot[key] === "string" ? snapshot[key] as string : "UNKNOWN";
}

function Metric({ label, value }: { label: string; value: string }) {
  return <article className="benchmark-metric-card"><span>{label}</span><strong>{value}</strong></article>;
}
