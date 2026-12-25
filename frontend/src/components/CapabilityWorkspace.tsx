import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { GpuCapacityEvidence, useGpuEvidenceTime } from "./GpuCapacityEvidence";
import { formatGpuBytes, gpuEvidence } from "../lib/gpu-evidence";
import { CapabilityDetails } from "./CapabilityDetails";
import { PromotionGate } from "./PromotionGate";
import type { OperatorIdentity } from "../lib/api";
import { CircleGauge, Clock3, KeyRound, Play, RefreshCw, ShieldCheck } from "lucide-react";

import { api, ApiError, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import { SafetyDialog } from "./SafetyDialog";
import { TabList, TabPanel } from "./TabList";
import type { TabDescriptor } from "./TabList";
import { formatDecimal, formatDateTime } from "../lib/format";
import type {
  CapabilityDeployment, CapabilityContractRecord, CapabilityEstate, DeploymentCandidate, GatewayInvokeResponse,
  GatewayRequest, OCRInvokeResponse, PlacementPlan, ProductionApproval, RuntimeProfile, SchedulerBudget, SchedulerPolicy, ServiceClient,
  ServiceClientCreated, SpeechTranscriptionResponse, VisionEmbeddingResponse,
} from "../types";

type View = "overview" | "scheduler" | "requests" | "clients" | "promotion" | "playground";
type CapabilityReadFailure = {
  kind: "offline" | "error" | "unknown";
  message: string;
  code: string;
  correlationId: string | null;
  retryable: boolean;
  nextAction: string;
};
type CapabilityReadState =
  | { kind: "loading" }
  | { kind: "fresh"; lastUpdatedAt: number }
  | { kind: "unavailable"; failure: CapabilityReadFailure }
  | { kind: "stale"; failure: CapabilityReadFailure; lastUpdatedAt: number };

const capabilityViews: TabDescriptor<View>[] = [
  { key: "overview", label: "overzicht" }, { key: "scheduler", label: "planner" },
  { key: "requests", label: "aanvragen" }, { key: "clients", label: "clients" },
  { key: "promotion", label: "promotie" }, { key: "playground", label: "testomgeving" },
];

export function CapabilityWorkspace({ onError, role = "viewer", targetDeploymentId }: { onError: (message: string | null) => void; role?: OperatorIdentity["role"]; targetDeploymentId?: string | null }) {
  const sessionReference = operatorCredentialReference();
  const sessionActive = Boolean(sessionReference) && role === "admin";
  const generation = operatorSessionVersion();
  const [view, setView] = useState<View>("overview");
  const [deployments, setDeployments] = useState<CapabilityDeployment[]>([]);
  const [contracts, setContracts] = useState<CapabilityContractRecord[]>([]);
  const [estate, setEstate] = useState<CapabilityEstate[]>([]);
  const [budgets, setBudgets] = useState<SchedulerBudget[]>([]);
  const [profiles, setProfiles] = useState<RuntimeProfile[]>([]);
  const [candidates, setCandidates] = useState<DeploymentCandidate[]>([]);
  const [requests, setRequests] = useState<GatewayRequest[]>([]);
  const [clients, setClients] = useState<ServiceClient[]>([]);
  const [approvals, setApprovals] = useState<ProductionApproval[]>([]);
  const [plans, setPlans] = useState<PlacementPlan[]>([]);
  const [policy, setPolicy] = useState<SchedulerPolicy | null>(null);
  const adminToken = sessionReference;
  const adminUnlocked = sessionActive;
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [publicRead, setPublicRead] = useState<CapabilityReadState>({ kind: "loading" });

  const publicRequest = useRef(0);
  const publicSnapshotAt = useRef<number | null>(null);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; publicRequest.current += 1; };
  }, []);

  const loadPublic = useCallback(async () => {
    const request = ++publicRequest.current;
    const session = operatorSessionVersion();
    const current = () => mounted.current && request === publicRequest.current && session === operatorSessionVersion();
    try {
      const [nextDeployments, nextBudgets, nextCandidates, nextEstate, nextProfiles, nextContracts] = await Promise.all([
        api.capabilityDeployments(), api.scheduler(), api.deploymentCandidates(), api.capabilityEstate(),
        api.runtimeProfiles(), api.capabilityContracts(),
      ]);
      if (!current()) return;
      setContracts(nextContracts);
      setDeployments(nextDeployments);
      setBudgets(nextBudgets);
      setCandidates(nextCandidates);
      setEstate(nextEstate);
      setProfiles(nextProfiles);
      const lastUpdatedAt = Date.now();
      publicSnapshotAt.current = lastUpdatedAt;
      setPublicRead({ kind: "fresh", lastUpdatedAt });
    } catch (cause: unknown) {
      if (!current()) return;
      const failure = capabilityReadFailure(cause);
      const lastUpdatedAt = publicSnapshotAt.current;
      setPublicRead(lastUpdatedAt === null
        ? { kind: "unavailable", failure }
        : { kind: "stale", failure, lastUpdatedAt });
    }
  }, []);

  const loadAdmin = useCallback(async (token: string) => {
    if (!sessionActive || generation !== operatorSessionVersion()) return;
    const [nextRequests, nextClients, nextApprovals, nextPlans, nextPolicy] = await Promise.all([
      api.gatewayRequests(token), api.serviceClients(token), api.productionApprovals(token),
      api.placementHistory(token), api.schedulerPolicy(token),
    ]);
    if (generation !== operatorSessionVersion()) return;
    setRequests(nextRequests);
    setClients(nextClients);
    setApprovals(nextApprovals);
    setPlans(nextPlans);
    setPolicy(nextPolicy);
  }, [sessionActive, generation]);

  useEffect(() => {
    Promise.all([loadPublic(), sessionActive ? loadAdmin(sessionReference) : Promise.resolve()])
      .catch((cause: unknown) => onError(errorMessage(cause)))
      .finally(() => setLoading(false));
  }, [loadAdmin, loadPublic, onError, sessionActive, sessionReference]);

  useEffect(() => {
    const interval = window.setInterval(() => {
      void loadPublic();
      if (adminUnlocked) loadAdmin(adminToken).catch((cause: unknown) => onError(errorMessage(cause)));
    }, 5000);
    return () => window.clearInterval(interval);
  }, [adminToken, adminUnlocked, loadAdmin, loadPublic, onError]);

  const refresh = async () => {
    onError(null);
    setRefreshing(true);
    try { await Promise.all([loadPublic(), sessionActive ? loadAdmin(adminToken) : Promise.resolve()]); }
    catch (cause: unknown) { onError(errorMessage(cause)); }
    finally { setRefreshing(false); }
  };
  if (loading || publicRead.kind === "loading") return <div className="state-card"><span className="state-spinner" />Capability-status laden…</div>;
  if (publicRead.kind === "unavailable") return <CapabilityReadNotice failure={publicRead.failure} onRetry={refresh} refreshing={refreshing} />;
  return <div className="capability-stack">
    {publicRead.kind === "stale" ? <CapabilityReadNotice failure={publicRead.failure} lastUpdatedAt={publicRead.lastUpdatedAt} onRetry={refresh} refreshing={refreshing} /> : null}
    <section className="capability-hero panel">
      <div><span className="eyebrow">Multi-capability-landschap</span><h2>{contracts.length} gedeclareerde contracten</h2><p>Routering per capability voor RAG, documenten, beeld en audio · geen modelnamen zichtbaar voor clients</p></div>
      <div className="capability-health"><strong>{deployments.length} deploymentrecords</strong><span>Bekijk hieronder de gezondheid per exacte koppeling.</span></div>
    </section>
    <div className="capability-toolbar">
      <TabList idPrefix="capability" label="Capability-beheer" className="capability-tabs" tabs={capabilityViews} active={view} onSelect={setView} />
      <button className="icon-action" aria-label="Capability-status vernieuwen" onClick={refresh}><RefreshCw size={15} /></button>
    </div>
    <TabPanel idPrefix="capability" active={view} className="capability-tabpanel">
      {view === "overview" ? <CapabilityDetails contracts={contracts} deployments={deployments} estate={estate} targetDeploymentId={targetDeploymentId} /> : null}
      {view === "scheduler" ? <><SchedulerView key={generation} refreshFailed={publicRead.kind !== "fresh"} budgets={budgets} deployments={deployments} plans={plans} policy={policy} token={adminToken} unlocked={adminUnlocked} onChanged={refresh} onError={onError} /><AdminBoundary unlocked={adminUnlocked}><></></AdminBoundary></> : null}
      {view === "requests" ? <AdminBoundary unlocked={adminUnlocked}><RequestHistory requests={requests} /></AdminBoundary> : null}
      {view === "clients" ? <AdminBoundary unlocked={adminUnlocked}><Clients clients={clients} token={adminToken} onChanged={() => loadAdmin(adminToken)} onError={onError} /></AdminBoundary> : null}
      {view === "promotion" ? <AdminBoundary unlocked={adminUnlocked}><PromotionGate key={generation} deployments={deployments} candidates={candidates} profiles={profiles} approvals={approvals} token={adminToken} onChanged={refresh} /></AdminBoundary> : null}
      {view === "playground" ? <Playground /> : null}
    </TabPanel>
  </div>;
}

function CapabilityReadNotice({ failure, lastUpdatedAt, onRetry, refreshing }: {
  failure: CapabilityReadFailure;
  lastUpdatedAt?: number;
  onRetry: () => Promise<void>;
  refreshing: boolean;
}) {
  const hasSnapshot = lastUpdatedAt !== undefined;
  const stateLabel = failure.kind === "offline" ? "OFFLINE" : hasSnapshot ? "Verouderd" : failure.kind === "unknown" ? "Onbekend" : "Fout";
  const stateClass = failure.kind === "offline" ? "offline" : hasSnapshot ? "stale" : failure.kind === "unknown" ? "unknown" : "error";
  return <section className={hasSnapshot ? "panel capability-read-notice" : "error-banner capability-read-notice"} role={hasSnapshot ? "status" : "alert"} aria-labelledby="capability-read-notice-title">
    <div><span className={`status-chip ${stateClass}`}>{stateLabel}</span><h2 id="capability-read-notice-title">{hasSnapshot ? "Capability-gegevens zijn mogelijk verouderd" : "De capability-status is niet beschikbaar"}</h2></div>
    {hasSnapshot
      ? <p>De laatste geslaagde momentopname werd gelezen op {formatTime(new Date(lastUpdatedAt).toISOString())}. De aantallen hieronder tonen die momentopname; de laatste leesactie is mislukt.</p>
      : <p>Er is geen betrouwbare momentopname geladen, dus de totalen voor contracten en deployments zijn onbekend. Een mislukte leesactie betekent niet dat het landschap leeg is.</p>}
    <div className="evidence-list">
      <Evidence label="Leesfout" value={failure.message} />
      <Evidence label="Foutcode" value={failure.code} />
      <Evidence label="Correlatie-ID" value={failure.correlationId ?? "Niet opgegeven"} />
      <Evidence label="Opnieuw te proberen" value={failure.retryable ? "Ja" : "Nee"} />
    </div>
    <p><strong>Volgende stap:</strong> {failure.nextAction}</p>
    <button type="button" onClick={() => void onRetry()} disabled={refreshing}>{refreshing ? "Opnieuw proberen…" : "Opnieuw proberen"}</button>
  </section>;
}

const placementVerdicts: Record<PlacementPlan["verdict"], string> = {
  ADMIT: "Zou toelaten",
  ADMIT_AFTER_EVICTION: "Zou toelaten na ontladen",
  QUEUE: "Zou wachten",
  REJECT_CAPACITY: "Zou weigeren wegens capaciteit",
  REJECT_HEALTH: "Zou weigeren wegens telemetrie",
  REJECT_POLICY: "Zou weigeren volgens beleid",
};

const placementReasons: Record<string, string> = {
  RESIDENCY_CONFLICT: "Een actieve workload houdt GPU-geheugen bezet.",
  VRAM_RELEASE_SETTLING: "De planner wacht op telemetrie die vrijgekomen geheugen bevestigt.",
  INSUFFICIENT_SCHEDULABLE_VRAM: "De planner heeft onvoldoende VRAM voor deze plaatsing.",
  SCHEDULER_STATE_STALE: "De actuele telemetrie bevestigt de GPU-capaciteit niet.",
  EXTERNAL_GPU_PRESSURE: "Onbeheerd GPU-gebruik beperkt de beschikbare capaciteit.",
  EXCLUSIVE_EXTERNAL_RESERVATION: "Een exclusieve externe reservering verhindert deze plaatsing.",
  MANAGED_IDLE_EVICTION_REQUIRED: "Inactieve ModelForge-workloads zouden moeten worden ontladen.",
};

function DryRunReceipt({ plan, budgets }: { plan: PlacementPlan; budgets: SchedulerBudget[] }) {
  const match = budgets.find((budget) => budget.compute_node_id === plan.node_id && budget.accelerator_id === plan.accelerator_id);
  const staleEvidence = plan.verdict === "REJECT_HEALTH" || plan.reason_codes.includes("SCHEDULER_STATE_STALE");
  const amount = (bytes: number) => formatGpuBytes(bytes, "niet beschikbaar");
  return <div className="gpu-dry-run" role="status" aria-label="Plaatsingsproef">
    <strong>{placementVerdicts[plan.verdict] ?? plan.verdict}</strong>
    <p>Er is geen GPU-geheugen toegewezen. Resultaat voor de plannertoestand op <time dateTime={plan.created_at}>{formatTime(plan.created_at)}</time>.</p>
    <p>{match ? <>{match.node_name} · <code>{match.accelerator_uuid}</code></> : <>Doel <code>{plan.node_id} / {plan.accelerator_id}</code> · geen passend actueel plannerbudget</>}</p>
    <dl><div><dt>Vereist</dt><dd>{amount(plan.required_vram_bytes)}</dd></div>{!staleEvidence && <><div><dt>Vooraf</dt><dd>{amount(plan.headroom_before_bytes)}</dd></div><div><dt>Na afloop, schatting</dt><dd>{amount(plan.headroom_after_bytes)}</dd></div></>}</dl>
    <ul>{plan.reason_codes.map((code) => <li key={code}>{placementReasons[code] ? `${placementReasons[code]} ` : ""}<code>{code}</code></li>)}</ul>
    {plan.evictions.length > 0 && <p>Zou ontladen: {plan.evictions.map((entry) => entry.capability).join(", ")}.</p>}
  </div>;
}

function SchedulerView({ budgets, deployments, plans, policy, token, unlocked, onChanged, onError, refreshFailed }: { refreshFailed: boolean; budgets: SchedulerBudget[]; deployments: CapabilityDeployment[]; plans: PlacementPlan[]; policy: SchedulerPolicy | null; token: string; unlocked: boolean; onChanged: () => Promise<void>; onError: (message: string | null) => void }) {
  const now = useGpuEvidenceTime();
  const [latest, setLatest] = useState<Record<string, PlacementPlan>>({});
  const [previewing, setPreviewing] = useState<string | null>(null);
  const previewGeneration = useRef(0);
  const [pendingUnload, setPendingUnload] = useState<CapabilityDeployment | null>(null);
  const [unloadAcknowledged, setUnloadAcknowledged] = useState(false);
  const [unloadPending, setUnloadPending] = useState(false);
  const [unloadError, setUnloadError] = useState<string | null>(null);
  const [unloadOutcome, setUnloadOutcome] = useState<string | null>(null);
  useEffect(() => () => { previewGeneration.current += 1; }, []);
  if (!budgets.length) return <div className="state-card">Er is geen versnellertelemetrie beschikbaar voor planning.</div>;
  const simulate = async (deploymentId: string) => {
    if (!unlocked || previewing) return;
    const request = ++previewGeneration.current;
    const session = operatorSessionVersion();
    const isCurrent = () => previewGeneration.current === request && session === operatorSessionVersion();
    setPreviewing(deploymentId);
    setLatest((current) => { const next = { ...current }; delete next[deploymentId]; return next; });
    try {
      const plan = await api.dryRunPlacement(deploymentId, "interactive", token);
      if (!isCurrent()) return;
      if (!plan?.dry_run || plan.deployment_id !== deploymentId) {
        onError("De planner gaf geen proefresultaat voor deze uitrol terug.");
        return;
      }
      setLatest((current) => ({ ...current, [deploymentId]: plan }));
    } catch (cause: unknown) {
      if (isCurrent()) onError(errorMessage(cause));
    } finally {
      if (isCurrent()) setPreviewing(null);
    }
  };
  const previewUnload = (deployment: CapabilityDeployment) => {
    setUnloadAcknowledged(false); setUnloadError(null); setUnloadOutcome(null); setPendingUnload(deployment);
  };
  const confirmUnload = async (deployment: CapabilityDeployment) => {
    // Guarded against a replayed handler so one acknowledgement can never evict residency twice.
    if (unloadPending) return;
    setUnloadPending(true); setUnloadError(null);
    try {
      await api.unloadDeployment(deployment.id, token);
      setPendingUnload(null); setUnloadAcknowledged(false);
      setUnloadOutcome(`Residentie voor ${deployment.capability}@${deployment.contract_version} is ontladen.`);
      await onChanged();
    } catch (cause: unknown) { setUnloadError(errorMessage(cause)); }
    finally { setUnloadPending(false); }
  };
  const changePolicy = async (deployment: CapabilityDeployment, value: string) => {
    try { await api.updateResidencyPolicy(deployment.id, value, token); await onChanged(); }
    catch (cause: unknown) { onError(errorMessage(cause)); }
  };
  const pauseLab = async () => {
    try { await api.updateSchedulerPolicy(!Boolean(policy?.configuration.lab_paused), token); await onChanged(); }
    catch (cause: unknown) { onError(errorMessage(cause)); }
  };
  return <div className="capability-stack"><section className="scheduler-grid">{budgets.map((budget) => {
    const current = gpuEvidence(budget, now, undefined, refreshFailed).plannerFree !== null;
    return <article className="panel scheduler-card" key={`${budget.compute_node_id}:${budget.accelerator_id}`}>
      <div className="panel-header"><div><span className="eyebrow">GPU-planningscockpit · {budget.node_name}</span><h2>{budget.accelerator_name}</h2></div>
        <span className={`status-chip ${current && budget.pressure_state === "NORMAL" ? "active" : "degraded"}`}>{current ? budget.pressure_state : "Planning niet bevestigd"}</span>
      </div>
      <GpuCapacityEvidence budget={budget} now={now} language="nl" refreshFailed={refreshFailed} />
    </article>;
  })}</section>{unlocked ? <><article className="panel evidence-list"><div className="panel-header"><div><span className="eyebrow">Residentiekaart · wat kan nu draaien?</span><h2>Beheerde capability-plaatsingen</h2></div><button onClick={pauseLab}>{Boolean(policy?.configuration.lab_paused) ? "LAB hervatten" : "LAB pauzeren"}</button></div>{deployments.map((item) => { const plan = latest[item.id]; return <div className="client-row" key={item.id}><div><strong>{item.capability}@{item.contract_version} · {item.residency.state.toUpperCase()}</strong><span>{item.production ? "productie" : "lab"} · {formatBytes(item.residency.measured_resident_vram_bytes)} · {item.residency.active_requests} actief · koude lading {formatMs(item.resource_envelope.cold_load_time_ms)}</span>{plan ? <DryRunReceipt plan={plan} budgets={budgets} /> : null}</div><div className="promotion-actions"><button disabled={previewing !== null} onClick={() => void simulate(item.id)}>{previewing === item.id ? "Proefrun loopt…" : "Proefrun"}</button><select aria-label={`Residentiebeleid voor ${item.capability}`} value={item.residency_policy} onChange={(event) => changePolicy(item, event.target.value)}><option value="always_warm">ALWAYS_WARM</option><option value="keep_warm">KEEP_WARM</option><option value="load_on_demand">LOAD_ON_DEMAND</option><option value="lab_only">LAB_ONLY</option></select><button className="danger" disabled={item.residency.active_requests > 0 || item.residency.state === "cold"} onClick={() => previewUnload(item)}>Inactieve ontladen</button></div></div>; })}</article><article className="panel evidence-list"><div className="panel-header"><div><span className="eyebrow">Plaatsingsgeschiedenis</span><h2>Recente begrensde beslissingen</h2></div><CircleGauge size={19}/></div>{plans.slice(0, 20).map((plan) => <Evidence key={plan.id ?? plan.decision_fingerprint} label={`${plan.capability} · ${plan.verdict}`} value={`${plan.reason_codes.join(", ")} · ${formatBytes(plan.headroom_before_bytes)} → ${formatBytes(plan.headroom_after_bytes)} · ${formatTime(plan.created_at)}`}/>)}</article></> : null}
    {unloadOutcome ? <p className="field-success" role="status">{unloadOutcome}</p> : null}
    {pendingUnload ? <SafetyDialog
      idPrefix="residency-unload"
      eyebrow="Voorvertoning van ingrijpende actie"
      title="Inactieve residentie ontladen?"
      subject={`${pendingUnload.capability}@${pendingUnload.contract_version}`}
      description="ModelForge verwijdert deze deployment uit het geheugen van de versneller. De dienstverlening wordt niet ingetrokken: de volgende aanvraag laadt het model opnieuw en draagt de kost van de koude lading. De residentie wordt alleen ontladen zolang er geen aanvraag actief is."
      facts={[
        { label: "Kanaal", value: pendingUnload.production ? "productie" : "lab" },
        { label: "Residentiestatus", value: pendingUnload.residency.state },
        { label: "Actieve aanvragen", value: String(pendingUnload.residency.active_requests) },
        { label: "Vrijgegeven resident VRAM", value: formatBytes(pendingUnload.residency.measured_resident_vram_bytes) },
        { label: "Volgende koude lading", value: formatMs(pendingUnload.resource_envelope.cold_load_time_ms) },
      ]}
      acknowledgement="Ik begrijp dat de volgende aanvraag voor deze capability de kost van de koude lading draagt."
      confirmLabel="Residentie ontladen"
      acknowledged={unloadAcknowledged}
      onAcknowledgedChange={setUnloadAcknowledged}
      pending={unloadPending}
      errorTitle="Ontladen geblokkeerd"
      error={unloadError}
      closeLabel="Voorvertoning van residentie-ontlading sluiten"
      onCancel={() => setPendingUnload(null)}
      onConfirm={() => void confirmUnload(pendingUnload)}
    /> : null}</div>;
}

function RequestHistory({ requests }: { requests: GatewayRequest[] }) {
  if (!requests.length) return <div className="state-card">Er zijn nog geen metadata van gatewayaanvragen. Invoertekst wordt nooit getoond of bewaard.</div>;
  return <article className="panel table-panel"><div className="panel-header"><div><span className="eyebrow">Privacyvriendelijke geschiedenis</span><h2>Gatewayaanvragen</h2></div><Clock3 size={19}/></div><div className="operation-table"><div className="table-head"><span>Aanvraag</span><span>Client</span><span>Status</span><span>Pad</span><span>Wachtrij</span><span>Totaal</span><span>Tijd</span></div>{requests.map((request) => <div className="table-row" key={request.request_id}><code>{request.request_id.slice(0, 8)}…</code><span>{request.client ?? "geweigerde identiteit"}</span><span className={`registry-status ${request.status}`}>{request.failure_code ?? request.status}</span><span>{request.cold == null ? "—" : request.cold ? "koud" : "warm"}</span><span>{formatMs(request.queue_time_ms)}</span><span>{formatMs(request.total_latency_ms)}</span><span>{formatTime(request.created_at)}</span></div>)}</div></article>;
}

function Clients({ clients, token, onChanged, onError }: { clients: ServiceClient[]; token: string; onChanged: () => Promise<void>; onError: (message: string | null) => void }) {
  const [name, setName] = useState("modelforge-m5-acceptance");
  const [rpm, setRpm] = useState(60);
  const [created, setCreated] = useState<ServiceClientCreated | null>(null);
  const submit = async (event: FormEvent) => {
    event.preventDefault(); onError(null);
    try { setCreated(await api.createServiceClient({ name, allowed_capabilities: ["rag.embedding@1"], requests_per_minute: rpm, max_concurrent_requests: 1 }, token)); await onChanged(); }
    catch (cause: unknown) { onError(errorMessage(cause)); }
  };
  const revoke = async (clientId: string) => {
    onError(null);
    try { await api.revokeServiceCredential(clientId, token); await onChanged(); }
    catch (cause: unknown) { onError(errorMessage(cause)); }
  };
  return <section className="grid-two"><form className="panel client-form" onSubmit={submit}><span className="eyebrow">Beperkte identiteit</span><h2>Serviceclient aanmaken</h2><label>Naam<input required pattern="[a-z][a-z0-9-]*" value={name} onChange={(event) => setName(event.target.value)} /></label><label>Aanvragen per minuut<input type="number" min="1" max="10000" value={rpm} onChange={(event) => setRpm(Number(event.target.value))} /></label><p>Het bereik ligt vast op <code>rag.embedding@1</code>; gelijktijdigheid start voorzichtig op één.</p><button type="submit"><KeyRound size={15}/>Eenmalige toegangssleutel aanmaken</button>{created ? <div className="one-time-secret"><strong>Kopieer deze toegangssleutel nu</strong><code>{created.credential}</code><small>Alleen de hash wordt bewaard. Ze kan niet opnieuw worden opgehaald.</small></div> : null}</form><article className="panel evidence-list"><div className="panel-header"><div><span className="eyebrow">Serviceclients</span><h2>Geautoriseerde afnemers</h2></div><KeyRound size={19}/></div>{clients.length ? clients.map((client) => <div className="client-row" key={client.id}><div><strong>{client.name}</strong><span>{client.allowed_capabilities.join(", ")} · {client.requests_per_minute}/min · laatst gebruikt {formatTime(client.last_used_at)}</span></div><button className="danger" disabled={client.status !== "active"} onClick={() => revoke(client.id)}>{client.status === "active" ? "Intrekken" : "Ingetrokken"}</button></div>) : <p>Nog geen serviceclients aangemaakt.</p>}</article></section>;
}

type ModalityResult = GatewayInvokeResponse | OCRInvokeResponse | VisionEmbeddingResponse | SpeechTranscriptionResponse;

async function fileBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function Playground() {
  const [capability, setCapability] = useState<"rag.embedding" | "document.ocr" | "vision.embedding" | "speech.transcription">("rag.embedding");
  const [credential, setCredential] = useState("");
  const [input, setInput] = useState("ModelForge capability gateway test");
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<ModalityResult | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const invoke = async (event: FormEvent) => {
    event.preventDefault(); setFailure(null); setRunning(true);
    try {
      if (capability === "rag.embedding") setResult(await api.invokeEmbedding(input, credential));
      else {
        if (!file) throw new Error("Kies eerst een lokaal testbestand");
        const encoded = await fileBase64(file);
        if (capability === "document.ocr") {
          if (file.type !== "image/png" && file.type !== "image/jpeg") throw new Error("OCR accepteert PNG of JPEG");
          setResult(await api.invokeOcr(encoded, file.type, credential));
        } else if (capability === "vision.embedding") {
          if (file.type !== "image/png" && file.type !== "image/jpeg") throw new Error("Vision accepteert PNG of JPEG");
          setResult(await api.invokeVisionEmbedding(encoded, file.type, credential));
        } else {
          if (file.type !== "audio/wav" && !file.name.toLowerCase().endsWith(".wav")) throw new Error("Transcriptie accepteert WAV");
          setResult(await api.invokeTranscription(encoded, credential));
        }
      }
    }
    catch (cause: unknown) { setFailure(errorMessage(cause)); }
    finally { setRunning(false); }
  };
  const output = result ? ("data" in result ? `${result.data.length} × ${result.dimension} eindige waarden` : "text" in result ? result.text || "geldige lege tekst" : "getypeerde uitvoer") : "";
  return <form className="panel playground" onSubmit={invoke}><div className="panel-header"><div><span className="eyebrow">Echt gatewaypad</span><h2>Capability-testomgeving</h2></div><Play size={20}/></div><p>De client kiest een capability-contract. Hier wordt geen modelnaam, pad of runtime-engine aanvaard.</p><label>Capability<select value={capability} onChange={(event) => { setCapability(event.target.value as typeof capability); setResult(null); }}><option value="rag.embedding">rag.embedding@1</option><option value="document.ocr">document.ocr@1</option><option value="vision.embedding">vision.embedding@1</option><option value="speech.transcription">speech.transcription@1</option></select></label><label>Toegangssleutel van de service<input required type="password" autoComplete="off" value={credential} onChange={(event) => setCredential(event.target.value)} /></label>{capability === "rag.embedding" ? <label>Invoertekst<textarea required maxLength={8192} value={input} onChange={(event) => setInput(event.target.value)} /></label> : <label>{capability === "speech.transcription" ? "WAV-audio" : "PNG- of JPEG-afbeelding"}<input required type="file" accept={capability === "speech.transcription" ? ".wav,audio/wav" : "image/png,image/jpeg"} onChange={(event) => setFile(event.target.files?.[0] ?? null)} /></label>}<button disabled={running}>{running ? "Aanroepen…" : "Capability aanroepen"}</button>{failure ? <div className="error-banner"><strong>Getypeerde gatewayfout</strong><span>{failure}</span></div> : null}{result ? <div className="playground-result"><span className={`registry-status ${result.execution.cold ? "candidate" : "ready"}`}>{result.execution.cold ? "cold" : "warm"}</span><Evidence label="Aanvraag-ID" value={result.request_id}/><Evidence label="Uitvoer" value={output}/>{"embedding_space_id" in result ? <Evidence label="Embeddingruimte" value={result.embedding_space_id}/> : null}<Evidence label="Totaal / inferentie" value={`${formatMs(result.execution.timings.total_ms)} / ${formatMs(result.execution.timings.inference_ms)}`}/></div> : null}</form>;
}

function AdminBoundary({ unlocked, children }: { unlocked: boolean; children: ReactNode }) {
  return unlocked ? <>{children}</> : <div className="state-card">Alleen-lezen toegang. Beheeracties vereisen een actieve admin-Consolesessie.</div>;
}

function Evidence({ label, value }: { label: string; value: string }) { return <div className="evidence-row"><span>{label}</span><strong title={value}>{value}</strong></div>; }
function formatBytes(value: number): string { return `${formatDecimal(value / 1024 ** 3, 2)} GiB`; }
function formatMs(value?: number | null): string { return value == null ? "—" : `${formatDecimal(value, 1)} ms`; }
function formatTime(value?: string | null): string { return value ? formatDateTime(value) : "nooit"; }
function capabilityReadFailure(cause: unknown): CapabilityReadFailure {
  const apiFailure = cause instanceof ApiError ? cause : null;
  const offline = apiFailure === null && ((cause instanceof TypeError) || (typeof navigator !== "undefined" && navigator.onLine === false));
  const kind: CapabilityReadFailure["kind"] = offline ? "offline" : apiFailure ? "error" : "unknown";
  const failureCode = apiFailure?.details.failure_code;
  const code = typeof failureCode === "string" ? failureCode : apiFailure?.code ?? (apiFailure ? `HTTP_${apiFailure.status}` : offline ? "NETWORK_UNAVAILABLE" : "UNKNOWN_ERROR");
  const retryable = apiFailure ? apiFailure.status === 408 || apiFailure.status === 429 || apiFailure.status >= 500 : offline;
  const rawMessage = cause instanceof Error ? cause.message : "De capability-status kon niet worden gelezen";
  const message = rawMessage.replace(/\s+\(correlation [^)]+\)$/, "");
  const nextAction = offline
    ? "Herstel de verbinding met de ModelForge-API en probeer deze leesactie dan opnieuw."
    : apiFailure?.status === 401 || apiFailure?.status === 403
      ? "Controleer de actieve Console-identiteit en haar leestoegang en probeer dan opnieuw."
      : retryable
        ? "Probeer deze leesactie opnieuw. Blijft ze mislukken, deel dan de foutcode en het correlatie-ID met het operatorteam."
        : "Controleer het API-antwoord en de Console-toegang en probeer opnieuw nadat je de gemelde fout hebt verholpen.";
  return { kind, message, code, correlationId: apiFailure?.correlationId ?? null, retryable, nextAction };
}
function errorMessage(cause: unknown): string { return cause instanceof ApiError ? `${cause.message}${typeof cause.details.failure_code === "string" ? ` (${cause.details.failure_code})` : ""}` : cause instanceof Error ? cause.message : "Capability-actie mislukt"; }
