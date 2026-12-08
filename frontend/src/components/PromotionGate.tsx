import { useEffect, useRef, useState } from "react";
import { api, ApiError, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import type { CapabilityDeployment, DeploymentCandidate, ProductionApproval, RuntimeProfile } from "../types";

interface Props {
  deployments: CapabilityDeployment[]; candidates: DeploymentCandidate[];
  profiles: RuntimeProfile[]; approvals: ProductionApproval[]; token: string;
  onChanged: () => Promise<void>;
}
const reviews = [
  "Exact upstream revision and resolved commit reviewed", "Local artifact SHA-256 digests reviewed",
  "Artifact set contains safetensors only", "No remote repository code is required",
  "No pickle payload is present", "Supply-chain scanner evidence reviewed",
  "Artifact and derivation provenance is complete", "Offline runtime behavior reviewed",
  "Runtime dependency provenance reviewed", "License evidence and production use reviewed",
];

export function PromotionGate(props: Props) {
  const [selected, setSelected] = useState("");
  const candidate = props.candidates.find(item => item.id === selected);
  const profile = props.profiles.find(item => item.id === candidate?.runtime_profile_id);
  const binding = JSON.stringify([candidate?.id, candidate?.artifact_set_id, candidate?.runtime_profile_id,
    profile?.fingerprint, profile?.modality, profile?.artifact_set_id, candidate?.compute_node_id,
    candidate?.runtime_probe_id, candidate?.compatibility_assessment_id, candidate?.status, candidate?.production]);
  const stable = props.deployments.find(item => item.capability === "rag.embedding" && item.contract_version === 1 && item.production && item.status === "stable");
  return <article className="panel evidence-list promotion-gate"><span className="eyebrow">AUDITED PRODUCTION GATE · rag.embedding@1</span><h2>Promotion evidence</h2>
    <p>This gate supports only rag.embedding@1. LAB_READY and a declared embedding profile do not establish production permission. The server revalidates exact evidence.</p>
    {stable ? <section aria-label="Current stable deployment"><h3>Current stable deployment</h3><p>Direct replacement is blocked. Use the lifecycle and migration workflow to plan replacement and reindexing.</p><dl><dt>Deployment</dt><dd>{stable.id}</dd><dt>Candidate</dt><dd>{stable.deployment_candidate_id}</dd><dt>Approval</dt><dd>{stable.production_approval_id}</dd></dl></section> : <p>No stable rag.embedding@1 deployment is recorded.</p>}
    <label>Candidate binding<select value={selected} onChange={event => setSelected(event.target.value)}><option value="">Select an exact candidate</option>{props.candidates.map(item => <option key={item.id} value={item.id}>{props.profiles.find(profile => profile.id === item.runtime_profile_id)?.name ?? "Unknown profile"} · {item.id}</option>)}</select></label>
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
  const blocker = !candidate ? "Select a candidate; unavailable selections never fall back to another candidate."
    : !profile ? "The linked runtime profile is unavailable. Approval is blocked."
    : profile.artifact_set_id !== candidate.artifact_set_id ? "The profile artifact binding does not match the candidate."
    : profile.modality !== "embedding" ? "This profile does not declare embedding; it is outside this production gate."
    : candidate.status !== "lab_ready" || candidate.production || candidate.channel !== "lab" ? "An exact LAB_READY candidate is required."
    : stable ? "A stable deployment already exists; direct approval and promotion are blocked." : null;
  const matches = (item: ProductionApproval) => Boolean(candidate && item.deployment_candidate_id === candidate.id
    && item.artifact_set_id === candidate.artifact_set_id && item.runtime_profile_id === candidate.runtime_profile_id
    && item.compute_node_id === candidate.compute_node_id && item.status === "approved" && !item.revoked_at && !item.stale);
  const approval = approvals.find(item => item.id === approvalId && matches(item));
  const complete = reviews.every((_, index) => checked[index]) && license.trim().length > 0;
  const run = async (operation: () => Promise<unknown>) => {
    if (inFlight.current || blocker || !current()) return;
    inFlight.current = true; setPending(true); setError(null);
    try { await operation(); if (current()) await onChanged(); }
    catch (cause: unknown) { if (current()) setError(cause instanceof ApiError ? `${cause.message} (${String(cause.details.failure_code ?? "REQUEST_FAILED")})` : cause instanceof Error ? cause.message : "Promotion operation failed"); }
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
  return <section aria-label="Selected candidate evidence">
    {candidate ? <dl>{Object.entries({ Candidate: candidate.id, Artifact: candidate.artifact_set_id, Profile: candidate.runtime_profile_id, "Profile fingerprint": profile?.fingerprint ?? "unavailable", "Declared modality": profile?.modality ?? "unknown", Node: candidate.compute_node_id, Probe: candidate.runtime_probe_id, Assessment: candidate.compatibility_assessment_id }).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl> : null}
    {blocker ? <p role="status">{blocker}</p> : null}
    {candidate ? <><fieldset disabled={Boolean(blocker) || pending}><legend>Review this exact binding</legend><p>Verify each claim in Registry, Runtime and Evaluation before approval.</p>{reviews.map((label, index) => <label key={label}><input type="checkbox" checked={Boolean(checked[index])} onChange={event => setChecked(current => { const next = [...current]; next[index] = event.target.checked; return next; })} />{label}</label>)}<label>Reviewed license identifier<input value={license} onChange={event => setLicense(event.target.value)} /></label></fieldset>
      <label>Production approval<select value={approvalId} onChange={event => setApprovalId(event.target.value)} disabled={pending || Boolean(blocker)}><option value="">Select an exact approval</option>{approvals.filter(item => item.deployment_candidate_id === candidate.id).map(item => <option key={item.id} value={item.id} disabled={!matches(item)}>{item.id} · {matches(item) ? "available" : "unusable: stale, revoked, status or binding mismatch"}</option>)}</select></label></> : null}
    <div className="promotion-actions"><button disabled={Boolean(blocker) || !complete || pending || !current()} onClick={approve}>1. Record reviewed approval</button><button disabled={Boolean(blocker) || !approval || pending || !current()} onClick={promote}>2. Promote exact binding</button></div>
    {error ? <p role="alert">{error}</p> : null}
  </section>;
}
