import { useEffect, useRef, useState } from "react";
import { api, ApiError, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import type { CapabilityDeployment, DeploymentCandidate, ProductionApproval, RuntimeProfile } from "../types";

interface Props {
  deployments: CapabilityDeployment[]; candidates: DeploymentCandidate[];
  profiles: RuntimeProfile[]; approvals: ProductionApproval[]; token: string;
  onChanged: () => Promise<void>;
}
const reviews = [
  "Exacte upstream-revisie en opgeloste commit nagekeken", "Lokale SHA-256-digests van artifacts nagekeken",
  "Artifactset bevat enkel safetensors", "Er is geen code uit een externe repository nodig",
  "Geen pickle-payload aanwezig", "Bewijs van de supply-chain-scanner nagekeken",
  "Herkomst van artifact en afleiding is volledig", "Offline runtime-gedrag nagekeken",
  "Herkomst van runtime-afhankelijkheden nagekeken", "Licentiebewijs en productiegebruik nagekeken",
];

export function PromotionGate(props: Props) {
  const [selected, setSelected] = useState("");
  const candidate = props.candidates.find(item => item.id === selected);
  const profile = props.profiles.find(item => item.id === candidate?.runtime_profile_id);
  const binding = JSON.stringify([candidate?.id, candidate?.artifact_set_id, candidate?.runtime_profile_id,
    profile?.fingerprint, profile?.modality, profile?.artifact_set_id, candidate?.compute_node_id,
    candidate?.runtime_probe_id, candidate?.compatibility_assessment_id, candidate?.status, candidate?.production]);
  const stable = props.deployments.find(item => item.capability === "rag.embedding" && item.contract_version === 1 && item.production && item.status === "stable");
  return <article className="panel evidence-list promotion-gate"><span className="eyebrow">GEAUDITEERDE PRODUCTIEPOORT · rag.embedding@1</span><h2>Promotiebewijs</h2>
    <p>Deze poort ondersteunt enkel rag.embedding@1. LAB_READY en een opgegeven embeddingprofiel geven op zich geen toestemming voor productie. De server valideert het exacte bewijs opnieuw.</p>
    {stable ? <section aria-label="Huidige stabiele uitrol"><h3>Huidige stabiele uitrol</h3><p>Rechtstreeks vervangen is geblokkeerd. Gebruik de levenscyclus- en migratieworkflow om vervanging en herindexering te plannen.</p><dl><dt>Uitrol</dt><dd>{stable.id}</dd><dt>Kandidaat</dt><dd>{stable.deployment_candidate_id}</dd><dt>Goedkeuring</dt><dd>{stable.production_approval_id}</dd></dl></section> : <p>Er is geen stabiele rag.embedding@1-uitrol geregistreerd.</p>}
    <label>Kandidaatkoppeling<select value={selected} onChange={event => setSelected(event.target.value)}><option value="">Kies een exacte kandidaat</option>{props.candidates.map(item => <option key={item.id} value={item.id}>{props.profiles.find(profile => profile.id === item.runtime_profile_id)?.name ?? "Onbekend profiel"} · {item.id}</option>)}</select></label>
    <BindingReview key={binding} {...props} candidate={candidate} profile={profile} stable={Boolean(stable)} />
  </article>;
}
function BindingReview({ candidate, profile, stable, approvals, token, onChanged }: Props & { candidate?: DeploymentCandidate; profile?: RuntimeProfile; stable: boolean }) {
  const [checked, setChecked] = useState<boolean[]>([]);
  const [license, setLicense] = useState("");
  const [approvalId, setApprovalId] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const alive = useRef(true);
  const generation = operatorSessionVersion();
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const current = () => alive.current && generation === operatorSessionVersion() && Boolean(operatorCredentialReference());
  const blocker = !candidate ? "Kies een kandidaat; een niet-beschikbare keuze valt nooit terug op een andere kandidaat."
    : !profile ? "Het gekoppelde runtimeprofiel is niet beschikbaar. Goedkeuring is geblokkeerd."
    : profile.artifact_set_id !== candidate.artifact_set_id ? "De artifactkoppeling van het profiel komt niet overeen met de kandidaat."
    : profile.modality !== "embedding" ? "Dit profiel verklaart geen embedding; het valt buiten deze productiepoort."
    : candidate.status !== "lab_ready" || candidate.production || candidate.channel !== "lab" ? "Een exacte LAB_READY-kandidaat is vereist."
    : stable ? "Er bestaat al een stabiele uitrol; rechtstreekse goedkeuring en promotie zijn geblokkeerd." : null;
  const matches = (item: ProductionApproval) => Boolean(candidate && item.deployment_candidate_id === candidate.id
    && item.artifact_set_id === candidate.artifact_set_id && item.runtime_profile_id === candidate.runtime_profile_id
    && item.compute_node_id === candidate.compute_node_id && item.status === "approved" && !item.revoked_at && !item.stale);
  const approval = approvals.find(item => item.id === approvalId && matches(item));
  const complete = reviews.every((_, index) => checked[index]) && license.trim().length > 0;
  const run = async (operation: () => Promise<unknown>) => {
    if (inFlight.current || blocker || !current()) return;
    inFlight.current = true; setPending(true); setError(null);
    try { await operation(); if (current()) await onChanged(); }
    catch (cause: unknown) { if (current()) setError(cause instanceof ApiError ? `${cause.message} (${String(cause.details.failure_code ?? "REQUEST_FAILED")})` : cause instanceof Error ? cause.message : "Promotiebewerking mislukt"); }
    finally { inFlight.current = false; if (current()) setPending(false); }
  };
  const approve = () => {
    if (!candidate || !complete) return;
    void run(() => api.approveProduction(candidate.id, {
      capability: "rag.embedding", contract_version: 1, approved_by: "operator-ui",
      reason: "Exact production evidence explicitly reviewed and accepted by operator.",
      supply_chain_review: { exact_revision_reviewed: true, artifact_hashes_reviewed: true, safetensors_only: true,
        remote_code_required: false, pickle_present: false, scanner_evidence_reviewed: true, provenance_complete: true,
        runtime_offline_reviewed: true, dependency_provenance_reviewed: true, license_reviewed: true, license_identifier: license.trim() },
      deployment_config: { capability: "rag.embedding@1", max_concurrency: 1 },
    }, token));
  };
  const promote = () => {
    if (!candidate || !approval) return;
    void run(() => api.promoteCandidate(candidate.id, { production_approval_id: approval.id, residency_policy: "keep_warm", keep_warm_seconds: 900, max_concurrency: 1, max_queue_depth: 16, routing_weight: 100 }, token));
  };
  return <section aria-label="Bewijs van geselecteerde kandidaat">
    {candidate ? <dl>{Object.entries({ Kandidaat: candidate.id, Artifact: candidate.artifact_set_id, Profiel: candidate.runtime_profile_id, "Vingerafdruk profiel": profile?.fingerprint ?? "niet beschikbaar", "Opgegeven modaliteit": profile?.modality ?? "onbekend", Rekennode: candidate.compute_node_id, Probe: candidate.runtime_probe_id, Beoordeling: candidate.compatibility_assessment_id }).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl> : null}
    {blocker ? <p role="status">{blocker}</p> : null}
    {candidate ? <><fieldset disabled={Boolean(blocker) || pending}><legend>Deze exacte koppeling nakijken</legend><p>Controleer elke bewering in Registry, Runtime en Evaluatie vóór de goedkeuring.</p>{reviews.map((label, index) => <label key={label}><input type="checkbox" checked={Boolean(checked[index])} onChange={event => setChecked(current => { const next = [...current]; next[index] = event.target.checked; return next; })} />{label}</label>)}<label>Nagekeken licentie-ID<input value={license} onChange={event => setLicense(event.target.value)} /></label></fieldset>
      <label>Productiegoedkeuring<select value={approvalId} onChange={event => setApprovalId(event.target.value)} disabled={pending || Boolean(blocker)}><option value="">Kies een exacte goedkeuring</option>{approvals.filter(item => item.deployment_candidate_id === candidate.id).map(item => <option key={item.id} value={item.id} disabled={!matches(item)}>{item.id} · {matches(item) ? "beschikbaar" : "onbruikbaar: verouderd, ingetrokken, status of koppeling komt niet overeen"}</option>)}</select></label></> : null}
    <div className="promotion-actions"><button disabled={Boolean(blocker) || !complete || pending || !current()} onClick={approve}>1. Nagekeken goedkeuring vastleggen</button><button disabled={Boolean(blocker) || !approval || pending || !current()} onClick={promote}>2. Exacte koppeling promoveren</button></div>
    {error ? <p role="alert">{error}</p> : null}
  </section>;
}
