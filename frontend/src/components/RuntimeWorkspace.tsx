import { useCallback, useEffect, useRef, useState } from "react";
import { api, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import type { OperatorIdentity } from "../lib/api";
import type { CompatibilityAssessment, DeploymentCandidate, ExecutionApproval, HardwareState, RuntimeEnvironment, RuntimeProbe, RuntimeProfile } from "../types";
import { formatDecimal } from "../lib/format";

type RuntimeState = {
  environments: RuntimeEnvironment[]; profiles: RuntimeProfile[]; assessments: CompatibilityAssessment[];
  approvals: ExecutionApproval[]; probes: RuntimeProbe[]; candidates: DeploymentCandidate[]; hardware: HardwareState;
};
const emptyState: RuntimeState = { environments: [], profiles: [], assessments: [], approvals: [], probes: [], candidates: [], hardware: { overview: { status: "unknown", inventory_state: "unknown", node_count: 0, accelerator_count: 0 }, nodes: [] } };
const terminal = new Set(["completed", "failed", "cancelled"]);
const label = (value: string) => value.replaceAll("_", " ").toUpperCase();
const measure = (value: unknown, divisor: number, suffix: string) => typeof value === "number" && Number.isFinite(value) ? `${formatDecimal(value / divisor, 2)} ${suffix}` : "onbekend";
const approvalUsable = (item: ExecutionApproval) => item.scope === "lab_execution" && item.status === "approved" && !item.stale && !item.revoked_at && (!item.expires_at || Date.parse(item.expires_at) > Date.now());

export function RuntimeWorkspace({ role = "viewer" }: { role?: OperatorIdentity["role"] }) {
  const [state, setState] = useState<RuntimeState>(emptyState);
  const [profileId, setProfileId] = useState("");
  const [nodeId, setNodeId] = useState("");
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(false);
  const requestId = useRef(0);
  const mutation = useRef(false);
  const generation = operatorSessionVersion();
  const current = useCallback(() => mounted.current && generation === operatorSessionVersion() && Boolean(operatorCredentialReference()), [generation]);
  const load = useCallback(async () => {
    const request = ++requestId.current;
    const valid = () => current() && request === requestId.current;
    try {
      const [environments, profiles, assessments, approvals, probes, candidates, hardware] = await Promise.all([
        api.runtimeEnvironments(), api.runtimeProfiles(), api.compatibilityAssessments(), api.executionApprovals(), api.runtimeProbes(), api.deploymentCandidates(), api.hardware(),
      ]);
      if (!valid()) return;
      setState({ environments, profiles, assessments, approvals, probes, candidates, hardware });
      setProfileId(id => profiles.some(item => item.id === id) ? id : "");
      setNodeId(id => hardware.nodes.some(item => item.id === id) ? id : "");
      setError(null);
    } catch (cause) {
      if (!valid()) return;
      setState(emptyState); setProfileId(""); setNodeId("");
      setError(cause instanceof Error ? cause.message : "Runtime-bewijs niet beschikbaar");
    } finally { if (valid()) setLoading(false); }
  }, [current]);
  useEffect(() => {
    mounted.current = true;
    setState(emptyState); setProfileId(""); setNodeId(""); setWorking(false);
    if (operatorCredentialReference()) { setLoading(true); void load(); } else setLoading(false);
    return () => { mounted.current = false; requestId.current += 1; };
  }, [load]);
  const active = state.probes.some(item => !terminal.has(item.status));
  useEffect(() => {
    if (!active) return;
    let stopped = false;
    let timer: number;
    const poll = async () => {
      await load();
      if (!stopped) timer = window.setTimeout(() => void poll(), 2000);
    };
    timer = window.setTimeout(() => void poll(), 2000);
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [active, load]);
  async function operate(action: () => Promise<unknown>, admin = false) {
    if (mutation.current || !current() || role === "viewer" || (admin && role !== "admin")) return;
    mutation.current = true; setWorking(true); setError(null);
    requestId.current += 1;
    try { await action(); if (current()) await load(); }
    catch (cause) { if (current()) setError(cause instanceof Error ? cause.message : "Runtime-bewerking mislukt"); }
    finally { mutation.current = false; if (current()) setWorking(false); }
  }
  const profile = state.profiles.find(item => item.id === profileId);
  const node = state.hardware.nodes.find(item => item.id === nodeId);
  const environment = state.environments.find(item => item.id === profile?.runtime_environment_id);
  const binding = JSON.stringify([generation, profile?.id, profile?.artifact_set_id, profile?.fingerprint, environment?.fingerprint, node?.id]);
  const canOperate = role !== "viewer" && current();
  if (loading) return <div className="state-card">Runtime-bewijs laden…</div>;
  return <div className="runtime-stack">
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
    <article className="panel runtime-boundary"><div><strong>Technische uitvoeringsgrens</strong><p>Geverifieerde bytes, statische compatibiliteit en expliciete LAB-goedkeuring zijn afzonderlijke poorten. Geslaagde historische probes bewijzen geen huidige compatibiliteit of productietoestemming.</p></div></article>
    {!canOperate ? <p role="status">Alleen-lezen runtime-bewijs. Voor beoordeling, probe en annulering is een geverifieerde operatorsessie nodig; LAB-goedkeuring vereist een beheerder.</p> : null}
    <button onClick={() => void load()} disabled={!current() || working}>Runtime-bewijs vernieuwen</button>
    <article className="panel runtime-controls"><h2>Runtimeprofiel en doelnode</h2>
      <label>Runtimeprofiel<select value={profileId} onChange={event => setProfileId(event.target.value)}><option value="">Kies een exact profiel</option>{state.profiles.map(item => <option key={item.id} value={item.id}>{item.name} · v{item.version} · {item.id}</option>)}</select></label>
      <label>Doelnode<select value={nodeId} onChange={event => setNodeId(event.target.value)}><option value="">Kies een exacte node</option>{state.hardware.nodes.map(item => <option key={item.id} value={item.id}>{item.display_name} · {item.liveness} · {item.id}</option>)}</select></label>
      {profile ? <dl className="runtime-facts"><Fact name="Profiel" value={profile.id} /><Fact name="ArtifactSet" value={profile.artifact_set_id} /><Fact name="Profielfingerprint" value={profile.fingerprint} /><Fact name="Adapter" value={`${profile.adapter}@${profile.runtime_version}`} /><Fact name="Modaliteit" value={profile.modality} /><Fact name="Image" value={profile.image_digest} /><Fact name="Externe code" value={profile.trust_remote_code} /><Fact name="Netwerk-egress" value={profile.network_egress} /><Fact name="Omgeving" value={environment?.fingerprint} /></dl> : <p>Kies een profiel om de onveranderlijke runtime-herkomst te bekijken.</p>}
    </article>
    <RuntimeBinding key={binding} state={state} profile={profile} nodeId={node?.id} role={role} working={working} canOperate={canOperate} operate={operate} />
  </div>;
}

function Fact({ name, value }: { name: string; value: unknown }) {
  return <div><dt>{name}</dt><dd>{typeof value === "boolean" ? (value ? "ja" : "nee") : typeof value === "string" && value.length ? value : typeof value === "number" && Number.isFinite(value) ? value : "onbekend"}</dd></div>;
}

function RuntimeBinding({ state, profile, nodeId, role, working, canOperate, operate }: {
  state: RuntimeState; profile?: RuntimeProfile; nodeId?: string; role: OperatorIdentity["role"]; working: boolean; canOperate: boolean;
  operate: (action: () => Promise<unknown>, admin?: boolean) => Promise<void>;
}) {
  const [assessmentId, setAssessmentId] = useState("");
  const [approvalId, setApprovalId] = useState("");
  const [probeId, setProbeId] = useState("");
  const [operator, setOperator] = useState("");
  const [reason, setReason] = useState("");
  const matches = (item: { artifact_set_id: string; runtime_profile_id: string; compute_node_id: string }) => Boolean(profile && nodeId && item.artifact_set_id === profile.artifact_set_id && item.runtime_profile_id === profile.id && item.compute_node_id === nodeId);
  const assessments = state.assessments.filter(matches);
  const approvals = state.approvals.filter(item => item.artifact_set_id === profile?.artifact_set_id);
  const probes = state.probes.filter(matches);
  const assessment = assessments.find(item => item.id === assessmentId);
  const approval = approvals.find(item => item.id === approvalId);
  const probe = probes.find(item => item.id === probeId);
  const assessmentIdentity = JSON.stringify([assessment?.id, assessment?.environment_fingerprint, assessment?.stale, assessment?.status]);
  useEffect(() => { setReason(""); setOperator(""); }, [assessmentIdentity]);
  useEffect(() => {
    if (!assessment) setAssessmentId("");
    if (!approval) setApprovalId("");
    if (!probe) setProbeId("");
  }, [assessment, approval, probe]);
  const assessmentUsable = assessment && !assessment.stale && !assessment.blockers.length && ["compatible", "requires_probe"].includes(assessment.status);
  const canStart = Boolean(canOperate && !working && assessmentUsable && approval && approvalUsable(approval));
  const probeAssessment = state.assessments.find(item => item.id === probe?.compatibility_assessment_id && matches(item));
  // Completed probes fingerprint measured runtime facts; assessments fingerprint admission evidence.
  const historyCurrent = Boolean(probe && probeAssessment && !probeAssessment.stale);
  const candidates = state.candidates.filter(item => matches(item) && item.runtime_probe_id === probe?.id && item.compatibility_assessment_id === probe?.compatibility_assessment_id);
  return <>
    <section className="runtime-grid">
      <article className="panel runtime-controls"><h2>Statische compatibiliteitsmatrix</h2>
        {!profile || !nodeId ? <p>Kies zowel een exact profiel als een exacte node. Bewijs valt nooit terug op een andere combinatie.</p> : null}
        <button disabled={!canOperate || working || !profile || !nodeId} onClick={() => profile && nodeId && void operate(() => api.assessCompatibility(profile.artifact_set_id, profile.id, nodeId))}>Statische beoordeling uitvoeren</button>
        <label>Compatibiliteitsbeoordeling<select value={assessment?.id ?? ""} onChange={event => { setAssessmentId(event.target.value); setApprovalId(""); setReason(""); setOperator(""); }}><option value="">Kies een exacte beoordeling</option>{assessments.map(item => <option key={item.id} value={item.id}>{item.id} · {item.stale ? "Verouderd" : label(item.status)}</option>)}</select></label>
        <div className="runtime-matrix">{assessments.map(item => <button key={item.id} aria-pressed={assessment?.id === item.id} onClick={() => { setAssessmentId(item.id); setApprovalId(""); setReason(""); setOperator(""); }}>{item.id} · {item.stale ? "Verouderd" : label(item.status)}</button>)}</div>
        {assessment ? <><dl className="runtime-facts"><Fact name="Beoordelings-ID" value={assessment.id} /><Fact name="Integriteit" value={assessment.artifact_facts.integrity_status} /><Fact name="Statische compatibiliteit" value={label(assessment.status)} /><Fact name="Bewijsfingerprint" value={assessment.environment_fingerprint} /></dl>{assessment.stale ? <p role="status">Compatibiliteitsbewijs is verouderd: {assessment.stale_reason ?? "Bewijs gewijzigd"}</p> : null}{assessment.blockers.map(item => <p key={item}>Probe geblokkeerd: {label(item)}</p>)}</> : null}
      </article>
      <article className="panel runtime-controls"><h2>Exacte LAB-goedkeuring voor ArtifactSet</h2>
        <label>Uitvoeringsgoedkeuring<select value={approval?.id ?? ""} onChange={event => setApprovalId(event.target.value)}><option value="">Kies een exacte goedkeuring</option>{approvals.map(item => <option key={item.id} value={item.id}>{item.id} · {approvalUsable(item) ? "beschikbaar" : "onbruikbaar"}</option>)}</select></label>
        {approval ? <dl className="runtime-facts"><Fact name="Goedkeurings-ID" value={approval.id} /><Fact name="Goedkeuringsscope" value={approval.scope} /><Fact name="Goedkeuringsfingerprint" value={approval.evidence_fingerprint} /><Fact name="Verloopt" value={approval.expires_at ?? "Geen vervaldatum vastgelegd"} /><Fact name="Ingetrokken" value={approval.revoked_at ?? "Niet ingetrokken"} /><Fact name="Goedkeuring herbruikbaar" value={approvalUsable(approval)} /></dl> : null}
        {role === "admin" && canOperate && profile && nodeId ? <><p>Controleer exact artifact {profile.artifact_set_id}. Deze goedkeuring staat alleen LAB-uitvoering toe.</p><label>Goedgekeurd door<input value={operator} onChange={event => setOperator(event.target.value)} /></label><label>Reden van goedkeuring<textarea value={reason} onChange={event => setReason(event.target.value)} /></label><button disabled={working || operator.trim().length < 1 || reason.trim().length < 8} onClick={() => { if (operator.trim() && reason.trim().length >= 8) void operate(() => api.approveLabExecution(profile.artifact_set_id, operator.trim(), reason.trim()), true); }}>Exacte ArtifactSet goedkeuren voor LAB</button></> : <p>Voor het vastleggen van LAB-goedkeuring is een geverifieerde beheerderssessie nodig.</p>}
        <button disabled={!canStart} onClick={() => { if (canStart && assessment && approval && approvalUsable(approval)) void operate(() => api.startRuntimeProbe(assessment.id, approval.id)); }}>Gecontroleerde probe starten</button>
        <p>Starten gebruikt de geselecteerde beoordeling en goedkeuring. Hetzelfde verzoek herhalen levert de bestaande probe op. Na een eindresultaat is een nieuwe beoordeling nodig voor een nieuwe poging.</p>
      </article>
    </section>
    <article className="panel probe-detail"><h2>Probegeschiedenis voor geselecteerd profiel en node</h2>
      <label>Runtime-probe<select value={probe?.id ?? ""} onChange={event => setProbeId(event.target.value)}><option value="">Kies een exacte probe</option>{probes.map(item => <option key={item.id} value={item.id}>{item.id} · {label(item.status)}</option>)}</select></label>
      {probe ? <><h3>{label(probe.status)} · poging {probe.attempt_count}</h3><p>{historyCurrent ? "Historische probe gekoppeld aan een momenteel niet-verouderde beoordeling. Dit is geen productiegoedkeuring." : "Historisch bewijs: de huidige compatibiliteit is onbekend of verouderd. Dit resultaat is geen huidige uitvoeringstoestemming."}</p><dl className="runtime-facts"><Fact name="Probe-ID" value={probe.id} /><Fact name="Probe-node" value={probe.compute_node_id} /><Fact name="Probe-beoordeling" value={probe.compatibility_assessment_id} /><Fact name="Probe-goedkeuring" value={probe.execution_approval_id} /><Fact name="Probe-omgeving" value={probe.environment_fingerprint} /><Fact name="Fase" value={probe.phase} /><Fact name="Laadtijd" value={measure(probe.load_result.load_time_ms, 1, "ms")} /><Fact name="Inferentielatentie" value={measure(probe.inference_result.latency_ms, 1, "ms")} /><Fact name="Uitvoervorm" value={JSON.stringify(probe.inference_result.shape ?? probe.inference_result.output_shape ?? "onbekend")} /><Fact name="Piek-VRAM" value={measure(probe.measured_resources.peak_vram_bytes, 1024 ** 3, "GiB")} /><Fact name="Teruggewonnen VRAM" value={measure(probe.measured_resources.reclaimed_vram_bytes, 1024 ** 3, "GiB")} /><Fact name="Door worker gemelde vrijgave" value={probe.unload_result.reclaimed} /><Fact name="Fout" value={probe.failure_code ?? "geen"} /><Fact name="Gestart" value={probe.started_at} /><Fact name="Afgerond" value={probe.finished_at} /></dl>
        {probe.cancel_requested && !terminal.has(probe.status) ? <p role="status">Annulering aangevraagd; wacht op bevestiging van de worker. Vrijgave van resources is nog niet bevestigd.</p> : null}
        {!terminal.has(probe.status) ? <button className="danger" disabled={!canOperate || working || probe.cancel_requested} onClick={() => { if (canOperate && !working && !probe.cancel_requested) void operate(() => api.cancelRuntimeProbe(probe.id)); }}>Annulering van geselecteerde probe aanvragen</button> : null}
        {candidates.map(item => <section className="candidate-card" key={item.id}><h3>Deployment-kandidaat {item.id}</h3><dl className="runtime-facts"><Fact name="Kandidaatstatus" value={item.status} /><Fact name="Kandidaatkanaal" value={item.channel} /><Fact name="Kandidaat-productievlag" value={item.production} /><Fact name="Kandidaatprobe" value={item.runtime_probe_id} /></dl><p>Kandidaatgeschiedenis is gebonden aan exact deze probe; voor deployment- en productiebevoegdheid is apart bewijs nodig.</p></section>)}
      </> : <p>Kies een probe om het eigen bewijs te bekijken of annulering aan te vragen.</p>}
    </article>
  </>;
}
