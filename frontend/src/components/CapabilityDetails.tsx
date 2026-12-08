import { useEffect, useRef, useState } from "react";
import type { CapabilityContractRecord, CapabilityDeployment, CapabilityEstate } from "../types";

const identity = (item: CapabilityContractRecord) => `${item.key}@${item.version}`;
export function CapabilityDetails({ contracts, deployments, estate, targetDeploymentId }: {
  contracts: CapabilityContractRecord[]; deployments: CapabilityDeployment[]; estate: CapabilityEstate[]; targetDeploymentId?: string | null;
}) {
  const targetDeployment = targetDeploymentId ? deployments.find(item => item.id === targetDeploymentId) : undefined;
  const targetContract = targetDeployment ? contracts.find(item => item.key === targetDeployment.capability && item.version === targetDeployment.contract_version) : undefined;
  const targetContractIdentity = targetContract ? identity(targetContract) : "";
  const [selection, setSelection] = useState(() => ({ targetDeploymentId, contractIdentity: targetContract ? identity(targetContract) : "" }));
  const previousTarget = useRef({ targetDeploymentId, contractIdentity: targetContractIdentity });
  useEffect(() => {
    if (previousTarget.current.targetDeploymentId !== targetDeploymentId
      || previousTarget.current.contractIdentity !== targetContractIdentity) {
      previousTarget.current = { targetDeploymentId, contractIdentity: targetContractIdentity };
      setSelection({ targetDeploymentId, contractIdentity: targetContractIdentity });
    }
  }, [targetDeploymentId, targetContractIdentity]);
  const selected = selection.targetDeploymentId === targetDeploymentId
    ? selection.contractIdentity : targetContractIdentity;
  if (targetDeploymentId && (!targetDeployment || !targetContract)) {
    return <div className="state-card" role="status">Deployment {targetDeploymentId} was not found with its exact contract in the loaded capability index. No other deployment was selected.</div>;
  }
  const record = contracts.find(item => identity(item) === selected);
  if (!contracts.length) return <div className="state-card">Contract declarations are unavailable or empty. No capability details can be selected.</div>;
  return <div className="capability-details">
    <section className="project-grid" aria-label="Declared capability contracts">{contracts.map(item => {
      const serving = estate.find(value => value.capability === item.key && value.version === item.version);
      return <article className="panel project-card" key={identity(item)}>
        <span className="eyebrow">{item.contract.estate.category} · {item.contract.estate.resource_class}</span><h2>{identity(item)}</h2><p>{item.description}</p>
        <p>Serving model: <strong>{serving?.model ?? "none"}</strong>{serving?.revision ? ` · ${serving.revision.slice(0, 12)}…` : ""}</p>
        <p>Declared stability: {item.contract.estate.stability}</p><button aria-pressed={selected === identity(item)} onClick={() => setSelection({ targetDeploymentId, contractIdentity: identity(item) })}>Inspect {identity(item)}</button>
      </article>;
    })}</section>
    {record ? <ContractDetails key={identity(record)} record={record} deployments={deployments} estate={estate.find(item => item.capability === record.key && item.version === record.version)} initialDeploymentId={targetDeployment?.capability === record.key && targetDeployment.contract_version === record.version ? targetDeployment.id : undefined} />
      : <div className="state-card">Select an exact contract and version. A missing selection never switches to another contract.</div>}
  </div>;
}
function ContractDetails({ record, deployments, estate, initialDeploymentId }: { record: CapabilityContractRecord; deployments: CapabilityDeployment[]; estate?: CapabilityEstate; initialDeploymentId?: string }) {
  const [deploymentSelection, setDeploymentSelection] = useState(() => ({ targetDeploymentId: initialDeploymentId, deploymentId: initialDeploymentId ?? "" }));
  useEffect(() => {
    setDeploymentSelection({ targetDeploymentId: initialDeploymentId, deploymentId: initialDeploymentId ?? "" });
  }, [initialDeploymentId]);
  const selectedDeployment = deploymentSelection.targetDeploymentId === initialDeploymentId
    ? deploymentSelection.deploymentId : initialDeploymentId ?? "";
  const contract = record.contract;
  const bindings = deployments.filter(item => item.capability === record.key && item.contract_version === record.version);
  const selected = bindings.find(item => item.id === selectedDeployment);
  if (contract.capability !== record.key || contract.version !== record.version) return <p role="alert">The declaration identity is inconsistent. Contract details are unavailable.</p>;
  return <section aria-label={`Details for ${identity(record)}`} className="capability-stack">
    <article className="panel"><span className="eyebrow">CURRENT MODEL ACCESS</span><h2>{identity(record)} details</h2><p>{contract.estate.purpose}</p>
      <dl><Fact label="Serving model" value={estate?.model} /><Fact label="Serving revision" value={estate?.revision} /><Fact label="Current stable deployment" value={estate?.current_deployment_id} />
        <Fact label="Estate operational state" value={estate?.operational_state} /><Fact label="Estate evaluation state" value={estate?.evaluation_state} /><Fact label="Observed consumers" value={estate?.consumers?.join(", ")} />
      </dl><p>Projects call the stable capability name. This operator view exposes the concrete model and revision currently backing that route so model changes remain inspectable without leaking model identity into application code.</p>
    </article>
    <article className="panel"><span className="eyebrow">DECLARED CONTRACT</span><h3>Stable application contract</h3><dl><Fact label="Input modalities" value={contract.modalities.input.join(", ")} /><Fact label="Output modalities" value={contract.modalities.output.join(", ")} />
        <Fact label="Upgrade class" value={contract.upgrade_class} /><Fact label="Declared consumers" value={contract.estate.consumers.join(", ") || "none declared"} />
        <Fact label="Declared stability" value={contract.estate.stability} /><Fact label="Resource class" value={contract.estate.resource_class} />
      </dl><p>Declarations describe the contract. Deployment records and local validation evidence determine observed behavior and production permission.</p>
      {contract.vector ? <section aria-label="Declared vector contract"><h3>Declared vector contract</h3><dl><Fact label="Declared dimension" value={contract.vector.dimensionality} /><Fact label="Declared normalization" value={contract.vector.normalized} /><Fact label="Cross-deployment compatibility declared" value={contract.vector.cross_deployment_compatible} /></dl><p>Equal dimensions do not establish compatible vector spaces. Identity changes require the declared upgrade procedure.</p></section> : null}
    </article>
    <section className="grid-two"><article className="panel"><h3>SLO targets</h3><p>These are declared targets. They are not measured latency, availability or health.</p><dl><Fact label="Target p95 latency (ms)" value={contract.slo.latency_p95_ms} /><Fact label="Target availability (%)" value={contract.slo.availability_percent} /><Fact label="Target maximum concurrency" value={contract.slo.max_concurrency} /></dl></article>
      <article className="panel"><h3>Privacy and resource guidance</h3><dl><Fact label="Privacy classification" value={contract.privacy.classification} /><Fact label="Persistence allowed" value={contract.privacy.allow_persistence} /><Fact label="Payload logging allowed" value={contract.privacy.allow_logging_payloads} /><Fact label="Network egress allowed" value={contract.privacy.allow_network_egress} /><Fact label="Accelerator required" value={contract.resources.accelerator_required} /><Fact label="Minimum VRAM declared (MB)" value={contract.resources.minimum_vram_mb} /><Fact label="CPU fallback allowed" value={contract.resources.cpu_fallback_allowed} /><Fact label="Default residency" value={contract.default_residency} /><Fact label="Priority" value={contract.production_priority} /><Fact label="Fallback allowed" value={contract.fallback.allowed} /><Fact label="Fallback mode" value={contract.fallback.mode} /><Fact label="Fallback capability" value={contract.fallback.capability} /></dl></article></section>
    <article className="panel"><h3>Deployment records for {identity(record)}</h3><p>Choose an exact record to inspect technical binding evidence. The current stable deployment is labelled explicitly; no record is selected from ordering.</p>
      {!bindings.length ? <p>No deployment records exist for this exact contract version.</p> : <div className="project-grid">{bindings.map(item => <article className="project-card" key={item.id}><span className="eyebrow">{item.id === estate?.current_deployment_id ? "CURRENT STABLE" : `${item.channel.toUpperCase()} RECORD`}</span><h4>{item.id}</h4><dl><Fact label="Channel" value={item.channel} /><Fact label="Status" value={item.status} /><Fact label="Production flag" value={item.production} /><Fact label="Reported health" value={item.health_status} />{item.id === estate?.current_deployment_id ? <Fact label="Model" value={estate?.model} /> : null}</dl><button aria-pressed={selectedDeployment === item.id} onClick={() => setDeploymentSelection({ targetDeploymentId: initialDeploymentId, deploymentId: item.id })}>Inspect deployment {item.id}</button></article>)}</div>}
    </article>
    {selected ? <DeploymentDetails deployment={selected} /> : <p role="status">Select a deployment ID. Missing or removed records never fall back to another binding.</p>}
  </section>;
}
function DeploymentDetails({ deployment: item }: { deployment: CapabilityDeployment }) {
  return <article className="panel" aria-label={`Deployment details ${item.id}`}><span className="eyebrow">EXACT DEPLOYMENT RECORD</span><h3>{item.id}</h3><dl>
    <Fact label="Candidate ID" value={item.deployment_candidate_id} /><Fact label="Artifact set ID" value={item.artifact_set_id} /><Fact label="Runtime profile ID" value={item.runtime_profile_id} /><Fact label="Compute node ID" value={item.compute_node_id} /><Fact label="Production approval ID" value={item.production_approval_id} /><Fact label="Execution approval ID" value={item.execution_approval_id} />
    <Fact label="Runtime probe ID" value={item.provenance.runtime_probe_id} /><Fact label="Compatibility assessment ID" value={item.provenance.compatibility_assessment_id} /><Fact label="Configuration fingerprint" value={item.config_fingerprint} />
    <Fact label="Residency state" value={item.residency?.state} /><Fact label="Active requests" value={item.residency?.active_requests} /><Fact label="Measured load count" value={item.residency?.load_count} /><Fact label="Measured resident bytes" value={item.residency?.measured_resident_vram_bytes} />
    <Fact label="Resource envelope ID" value={item.resource_envelope?.id} /><Fact label="Envelope probe ID" value={item.resource_envelope?.runtime_probe_id} /><Fact label="Required VRAM bytes in envelope" value={item.resource_envelope?.required_vram_bytes} /><Fact label="Envelope stale" value={item.resource_envelope?.stale} /><Fact label="Envelope stale reason" value={item.resource_envelope?.stale_reason} />
    <Fact label="Embedding space ID" value={item.embedding_space?.id} />
    {item.embedding_space ? <><Fact label="Embedding identity digest" value={item.embedding_space.identity_digest} /><Fact label="Embedding dimension" value={item.embedding_space.dimension} /><Fact label="Embedding normalized" value={item.embedding_space.normalized} /><Fact label="Embedding migration class" value={item.embedding_space.migration_class} /></> : null}
  </dl><p>Approval references identify recorded evidence; they do not independently establish current permission or successful qualification.</p></article>;
}
function Fact({ label, value }: { label: string; value?: unknown }) {
  const text = typeof value === "boolean" ? String(value) : typeof value === "number" && Number.isFinite(value) ? String(value) : typeof value === "string" && value.length ? value : "unknown";
  return <div className="evidence-row"><dt>{label}</dt><dd>{text}</dd></div>;
}
