import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent, FormEvent } from "react";
import { api, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import type { OperatorIdentity } from "../lib/api";
import type { DeploymentCandidate, ExecutionApproval, HardwareState, LabCapability, LabInput, LabPreflightResponse, LabTarget, RuntimeProbe, RuntimeProfile } from "../types";

const families: { key: LabCapability; name: string; modality: string }[] = [
  { key: "rag.embedding", name: "Tekst-embedding", modality: "embedding" },
  { key: "rag.reranking", name: "Reranking", modality: "reranking" },
  { key: "document.ocr", name: "Document-OCR", modality: "document" },
  { key: "vision.embedding", name: "Visuele embedding", modality: "vision" },
  { key: "speech.transcription", name: "Spraaktranscriptie", modality: "audio" },
];
const limits = { timeout_seconds: 60, queue_timeout_seconds: 10, retention_seconds: 300, max_output_bytes: 65536, concurrency: 1 as const };
const MAX_FILE_BYTES = 360 * 1024;
const MAX_REQUEST_BYTES = 512 * 1024;
type Evidence = { candidates: DeploymentCandidate[]; profiles: RuntimeProfile[]; approvals: ExecutionApproval[]; probes: RuntimeProbe[]; hardware: HardwareState };
const empty: Evidence = { candidates: [], profiles: [], approvals: [], probes: [], hardware: { overview: { status: "unknown", inventory_state: "unknown", node_count: 0, accelerator_count: 0 }, nodes: [] } };
const approvalUsable = (item: ExecutionApproval) => item.scope === "lab_execution" && item.status === "approved" && !item.stale && !item.revoked_at && (!item.expires_at || Date.parse(item.expires_at) > Date.now());
const explanations: Record<string, string> = {
  INPUT_LIMIT_EXCEEDED: "De invoer overschrijdt de item- of tekstlimiet van de server. Verklein de invoer.",
  PAYLOAD_LIMIT_EXCEEDED: "De gecodeerde invoer overschrijdt de ingestelde gatewaylimiet (standaard 64 KiB). Gebruik een kleiner voorbeeld.",
  CAPABILITY_CONTRACT_UNAVAILABLE: "Deze capabilityversie is niet beschikbaar in de serverconfiguratie.",
  CANDIDATE_NOT_FOUND: "De gekozen kandidaat bestaat niet meer. Vernieuw het bewijs.",
  CANDIDATE_NOT_LAB_READY: "De kandidaat moet een LAB-klare kandidaat zonder productiestatus blijven.",
  TARGET_IDENTITY_MISMATCH: "Het gekozen artifact, profiel of de gekozen node komt niet meer overeen met de kandidaat.",
  EVIDENCE_MISSING: "Vereist bewijs voor goedkeuring, profiel, node, beoordeling of probe ontbreekt.",
  EVIDENCE_IDENTITY_MISMATCH: "Het beoordeelde bewijs hoort bij een ander exact doel.",
  CAPABILITY_PROFILE_MISMATCH: "Het gekozen runtimeprofiel ondersteunt deze capabilityfamilie niet.",
  RUNTIME_POLICY_UNSUPPORTED: "Deze LAB-controle vereist offline uitvoering met uitgeschakelde externe code.",
  NODE_NOT_READY: "De node is niet online, ingeschakeld en geschikt voor deze LAB-bewerking.",
  ASSESSMENT_STALE_OR_BLOCKED: "Het compatibiliteitsbewijs is gewijzigd of heeft onopgeloste blokkades. Bekijk het in Runtime.",
  LAB_APPROVAL_STALE: "De LAB-goedkeuring is verlopen, ingetrokken of komt niet meer overeen met het actuele artifactbewijs.",
  ARTIFACT_EVIDENCE_MISSING: "Actueel artifactbewijs is niet beschikbaar.",
  PROBE_NOT_COMPLETED: "Een geslaagd afgeronde, passende runtimeprobe is vereist.",
  PROBE_OUTPUT_INVALID: "De afgeronde probe bewijst het verwachte uitvoercontract niet.",
  PROBED_ACCELERATOR_MISSING: "De accelerator die de probe gebruikte, is niet meer beschikbaar op deze node.",
};

export function LabPreflightWorkspace({ role = "viewer" }: { role?: OperatorIdentity["role"] }) {
  const [evidence, setEvidence] = useState<Evidence>(empty);
  const [capability, setCapability] = useState<LabCapability | "">("");
  const [candidateId, setCandidateId] = useState("");
  const [approvalId, setApprovalId] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(false);
  const loadSequence = useRef(0);
  const generation = operatorSessionVersion();
  const current = useCallback(() => mounted.current && operatorSessionVersion() === generation && Boolean(operatorCredentialReference()), [generation]);
  const load = useCallback(async () => {
    if (!current()) return;
    const sequence = ++loadSequence.current;
    const valid = () => current() && sequence === loadSequence.current;
    setLoading(true);
    try {
      const [candidates, profiles, approvals, probes, hardware] = await Promise.all([api.deploymentCandidates(), api.runtimeProfiles(), api.executionApprovals(), api.runtimeProbes(), api.hardware()]);
      if (!valid()) return;
      setEvidence({ candidates, profiles, approvals, probes, hardware });
      setCandidateId(id => candidates.some(item => item.id === id) ? id : "");
      setApprovalId(id => approvals.some(item => item.id === id && approvalUsable(item)) ? id : "");
      setError(null);
    } catch {
      if (!valid()) return;
      setEvidence(empty); setCandidateId(""); setApprovalId("");
      setError("LAB-bewijs kon niet geladen worden. Vernieuw na het controleren van de verbinding.");
    } finally { if (valid()) setLoading(false); }
  }, [current]);
  useEffect(() => {
    mounted.current = true;
    setEvidence(empty); setCapability(""); setCandidateId(""); setApprovalId(""); setError(null);
    void load();
    return () => { mounted.current = false; loadSequence.current += 1; };
  }, [load]);
  const candidates = evidence.candidates.filter(item => !item.production && item.channel === "lab" && item.status === "lab_ready" && evidence.profiles.some(profile => profile.id === item.runtime_profile_id && profile.modality === families.find(family => family.key === capability)?.modality));
  const candidate = candidates.find(item => item.id === candidateId);
  const profile = evidence.profiles.find(item => item.id === candidate?.runtime_profile_id);
  const node = evidence.hardware.nodes.find(item => item.id === candidate?.compute_node_id);
  const probe = evidence.probes.find(item => item.id === candidate?.runtime_probe_id);
  const approvals = evidence.approvals.filter(item => item.artifact_set_id === candidate?.artifact_set_id);
  const approval = approvals.find(item => item.id === approvalId && approvalUsable(item) && item.id === probe?.execution_approval_id);
  const target: LabTarget | null = candidate && profile && node && approval ? { deployment_candidate_id: candidate.id, artifact_set_id: candidate.artifact_set_id, runtime_profile_id: candidate.runtime_profile_id, compute_node_id: candidate.compute_node_id, execution_approval_id: approval.id } : null;
  const bindingKey = JSON.stringify([generation, role, capability, candidate, profile, node, probe, approval]);
  return <div className="lab-preflight">
    <article className="panel"><h2>LAB-verzoek controleren</h2><p>Deze preview controleert een exacte kandidaat en een klein invoervoorbeeld. Er wordt geen inferentie uitgevoerd, geen resources gereserveerd, geen job aangemaakt en geen uitvoeringsrecht verleend.</p><p>De invoer blijft in het geheugen van deze weergave en wordt alleen verstuurd wanneer je ze controleert. De server geeft geredigeerde metadata terug. Als je het doel, de sessie of de capability wijzigt, worden invoer en resultaat gewist.</p></article>
    {error ? <p role="alert" className="error-banner">{error}</p> : null}
    {!current() || role === "viewer" ? <p role="status">Alleen-lezen weergave. Een geverifieerde operator- of beheerderssessie is vereist om een verzoek te controleren.</p> : null}
    <button type="button" disabled={loading || !current()} onClick={() => void load()}>{loading ? "LAB-bewijs vernieuwen…" : "LAB-bewijs vernieuwen"}</button>
    <article className="panel"><div className="grid-two">
      <label>LAB-capability<select value={capability} onChange={event => { setCapability(event.target.value as LabCapability | ""); setCandidateId(""); setApprovalId(""); }}><option value="">Kies een capability</option>{families.map(item => <option key={item.key} value={item.key}>{item.name} · {item.key}@1</option>)}</select></label>
      <label>LAB-kandidaat<select value={candidate?.id ?? ""} disabled={!capability} onChange={event => { setCandidateId(event.target.value); setApprovalId(""); }}><option value="">Kies een exacte kandidaat</option>{candidates.map(item => <option key={item.id} value={item.id}>{item.id} · {evidence.profiles.find(value => value.id === item.runtime_profile_id)?.name}</option>)}</select></label>
      <label>LAB-uitvoeringsgoedkeuring<select value={approval?.id ?? ""} disabled={!candidate} onChange={event => setApprovalId(event.target.value)}><option value="">Kies de beoordeelde goedkeuring</option>{approvals.map(item => <option key={item.id} value={item.id} disabled={!approvalUsable(item) || item.id !== probe?.execution_approval_id}>{item.id}{!approvalUsable(item) ? " · niet beschikbaar" : item.id !== probe?.execution_approval_id ? " · andere probe" : ""}</option>)}</select></label>
    </div>{capability && !loading && !candidates.length ? <p>Er is geen LAB-klare kandidaat met een passend profiel beschikbaar voor deze familie.</p> : null}
    {candidate ? <dl className="runtime-facts"><Fact name="Kandidaat" value={candidate.id} /><Fact name="Artifactset" value={candidate.artifact_set_id} /><Fact name="Runtimeprofiel" value={profile ? `${profile.name} · ${profile.id}` : "Niet beschikbaar"} /><Fact name="Doelnode" value={node ? `${node.display_name} · ${node.id} · ${node.liveness}` : "Niet beschikbaar"} /><Fact name="Runtimeprobe" value={candidate.runtime_probe_id} /><Fact name="Gekozen goedkeuring" value={approval?.id ?? "Niet gekozen"} /></dl> : <p>Kies een capability en een exacte kandidaat om de koppeling te bekijken.</p>}</article>
    <LabRequestForm key={bindingKey} capability={capability} target={target} probeId={candidate?.runtime_probe_id} assessmentId={candidate?.compatibility_assessment_id} generation={generation} canCheck={role !== "viewer" && current()} />
  </div>;
}

function Fact({ name, value }: { name: string; value: string | number }) { return <div><dt>{name}</dt><dd>{value}</dd></div>; }

function LabRequestForm({ capability, target, probeId, assessmentId, generation, canCheck }: { capability: LabCapability | ""; target: LabTarget | null; probeId?: string; assessmentId?: string; generation: number; canCheck: boolean }) {
  const [text, setText] = useState("");
  const [documents, setDocuments] = useState("");
  const [visionMode, setVisionMode] = useState<"text" | "image">("text");
  const [file, setFile] = useState<{ base64: string; mediaType: string; name: string } | null>(null);
  const [reading, setReading] = useState(false);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<LabPreflightResponse | null>(null);
  const mounted = useRef(false);
  const sequence = useRef(0);
  const fileSequence = useRef(0);
  const lock = useRef(false);
  const reader = useRef<FileReader | null>(null);
  const current = () => mounted.current && generation === operatorSessionVersion() && Boolean(operatorCredentialReference());
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; sequence.current += 1; fileSequence.current += 1; reader.current?.abort(); }; }, []);
  function changed() { sequence.current += 1; setResult(null); setError(null); }
  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    changed(); fileSequence.current += 1; reader.current?.abort(); setFile(null); setReading(false);
    const chosen = event.target.files?.[0];
    if (!chosen) return;
    const mediaType = chosen.type === "audio/x-wav" ? "audio/wav" : chosen.type;
    const allowed = capability === "speech.transcription" ? mediaType === "audio/wav" : mediaType === "image/png" || mediaType === "image/jpeg";
    if (!allowed || chosen.size === 0 || chosen.size > MAX_FILE_BYTES) { setError("Kies een niet-leeg PNG/JPEG-beeld of WAV-audiovoorbeeld voor deze familie, maximaal 360 KiB."); event.target.value = ""; return; }
    const token = fileSequence.current;
    const next = new FileReader(); reader.current = next; setReading(true);
    next.onload = () => {
      if (!current() || token !== fileSequence.current) return;
      setReading(false);
      const data = typeof next.result === "string" ? next.result.split(",")[1] : undefined;
      if (!data) { setError("Het voorbeeld kon niet gelezen worden."); return; }
      setFile({ base64: data, mediaType, name: chosen.name });
    };
    next.onerror = () => { if (current() && token === fileSequence.current) { setReading(false); setError("Het voorbeeld kon niet gelezen worden."); } };
    next.readAsDataURL(chosen);
  }
  function input(): LabInput | null {
    if (capability === "rag.embedding" && text.trim()) return { capability, payload: { input: text, input_type: "raw" } };
    if (capability === "rag.reranking" && text.trim()) {
      const items = documents.split(/\r?\n/).filter(value => value.trim()).map((value, index) => ({ id: `document-${index + 1}`, text: value }));
      if (items.length && items.length <= 40) return { capability, payload: { query: text, documents: items, top_n: Math.min(10, items.length) } };
    }
    if (capability === "vision.embedding" && visionMode === "text" && text.trim()) return { capability, payload: { items: [{ text }] } };
    if (capability === "vision.embedding" && visionMode === "image" && file && (file.mediaType === "image/png" || file.mediaType === "image/jpeg")) return { capability, payload: { items: [{ image_base64: file.base64, media_type: file.mediaType }] } };
    if (capability === "document.ocr" && file && (file.mediaType === "image/png" || file.mediaType === "image/jpeg")) return { capability, payload: { content_base64: file.base64, media_type: file.mediaType, language_hint: "auto" } };
    if (capability === "speech.transcription" && file) return { capability, payload: { audio_base64: file.base64, media_type: "audio/wav", language: "auto" } };
    return null;
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    const selectedInput = input();
    if (lock.current || !current() || !canCheck || !target || !selectedInput || reading) return;
    const body = { target, input: selectedInput, contract_version: 1 as const, limits };
    if (new TextEncoder().encode(JSON.stringify(body)).length > MAX_REQUEST_BYTES) { setError("Het volledige verzoek overschrijdt de previewlimiet van 512 KiB. Gebruik een kleiner voorbeeld."); return; }
    lock.current = true; const token = ++sequence.current; setWorking(true); setResult(null); setError(null);
    try {
      const response = await api.labPreflight(body);
      if (!current() || token !== sequence.current) return;
      if ((response.checks_passed && (!response.binding || response.blockers.length > 0)) || response.execution_started !== false || response.permission_granted !== false || (response.binding && (response.binding.runtime_probe_id !== probeId || response.binding.compatibility_assessment_id !== assessmentId || response.binding.capability !== capability || response.binding.contract_version !== 1 || Object.entries(target).some(([key, value]) => response.binding?.[key as keyof LabTarget] !== value)))) { setError("Het preflightantwoord komt niet overeen met dit exacte verzoek. Vernieuw het bewijs en controleer opnieuw."); return; }
      setResult(response);
    } catch { if (current() && token === sequence.current) setError("Het verzoek kon niet gecontroleerd worden. Controleer de invoerlimieten en de sessie, vernieuw het bewijs en probeer opnieuw."); }
    finally { lock.current = false; if (current()) setWorking(false); }
  }
  const needsFile = capability === "document.ocr" || capability === "speech.transcription" || (capability === "vision.embedding" && visionMode === "image");
  return <article className="panel"><h3>Klein invoervoorbeeld</h3><p>Controles gebruiken een runtimelimiet van 60 seconden, een wachtrijlimiet van 10 seconden, één gelijktijdige run, een uitvoerlimiet van 64 KiB en een bewaarbeleid van 300 seconden. Dit zijn voorgestelde limieten; deze controle plant of bewaart niets.</p>
    <form onSubmit={event => void submit(event)}>
      <fieldset disabled={!canCheck || !target || working}><legend>Previewinvoer</legend>
        {capability === "vision.embedding" ? <label>Type visuele invoer<select value={visionMode} onChange={event => { changed(); setVisionMode(event.target.value as "text" | "image"); setText(""); setFile(null); fileSequence.current += 1; reader.current?.abort(); setReading(false); }}><option value="text">Tekst</option><option value="image">Afbeelding</option></select></label> : null}
        {capability && !needsFile ? <label>{capability === "rag.reranking" ? "Rankingquery" : "Voorbeeldtekst"}<textarea value={text} maxLength={capability === "rag.embedding" ? 8192 : 4000} rows={4} onChange={event => { changed(); setText(event.target.value); }} /></label> : null}
        {capability === "rag.reranking" ? <label>Documenten, één per regel<textarea value={documents} maxLength={60000} rows={5} onChange={event => { changed(); setDocuments(event.target.value); }} /><span>Maximaal 40 documenten. De resultaatlimiet is het kleinste van 10 en het aantal documenten.</span></label> : null}
        {needsFile ? <label>{capability === "speech.transcription" ? "WAV-audiovoorbeeld" : "Afbeeldingsvoorbeeld"}<input type="file" accept={capability === "speech.transcription" ? ".wav,audio/wav,audio/x-wav" : ".png,.jpg,.jpeg,image/png,image/jpeg"} onChange={chooseFile} /><span>Maximaal 360 KiB voor het lezen; het volledige previewverzoek is beperkt tot 512 KiB. De ingestelde gatewaylimiet van de server kan lager zijn.</span></label> : null}
        {reading ? <p role="status">Voorbeeld in het geheugen lezen…</p> : file ? <p>Voorbeeld geladen: {file.name}</p> : null}
        <button type="submit" disabled={!target || !canCheck || working || reading || !input()}>{working ? "Verzoek controleren…" : "Verzoek controleren"}</button>
      </fieldset>
    </form>
    {error ? <p role="alert" className="error-banner">{error}</p> : null}
    {result ? <section aria-label="Preflight-resultaat" aria-live="polite"><h3>{result.checks_passed ? "Momentopnamecontroles geslaagd" : "Verzoek geblokkeerd"}</h3><p>Er is geen inferentie uitgevoerd. Er is geen uitvoeringsrecht verleend. Een toekomstige run moet het actuele bewijs en de beschikbaarheid van resources opnieuw controleren.</p>{result.blockers.length ? <ul>{result.blockers.map(code => <li key={code}>{explanations[code] ?? "De server meldde een onopgeloste preflightblokkade. Bekijk het actuele bewijs voor je opnieuw probeert."} <code>{/^[A-Z_]{1,80}$/.test(code) ? code : "UNKNOWN_BLOCKER"}</code></li>)}</ul> : null}<dl className="runtime-facts"><Fact name="Invoer-SHA-256" value={result.input_summary.sha256} /><Fact name="Invoeritems" value={result.input_summary.item_count} /><Fact name="Gecodeerde invoerbytes" value={result.input_summary.encoded_bytes} />{result.binding ? <><Fact name="Gecontroleerde kandidaat" value={result.binding.deployment_candidate_id} /><Fact name="Profielvingerafdruk" value={result.binding.runtime_profile_fingerprint} /><Fact name="Beoordelingsvingerafdruk" value={result.binding.assessment_fingerprint} /><Fact name="Runtimevingerafdruk van probe" value={result.binding.probe_environment_fingerprint} /></> : null}</dl></section> : null}
  </article>;
}
