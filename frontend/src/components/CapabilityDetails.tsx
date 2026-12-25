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
    return <div className="state-card" role="status">Deployment {targetDeploymentId} is niet gevonden met het exacte contract in de geladen capability-index. Er is geen andere deployment geselecteerd.</div>;
  }
  const record = contracts.find(item => identity(item) === selected);
  if (!contracts.length) return <div className="state-card">Contractdeclaraties zijn niet beschikbaar of leeg. Er kunnen geen capability-details worden gekozen.</div>;
  return <div className="capability-details">
    <section className="project-grid" aria-label="Gedeclareerde capability-contracten">{contracts.map(item => {
      const serving = estate.find(value => value.capability === item.key && value.version === item.version);
      return <article className="panel project-card" key={identity(item)}>
        <span className="eyebrow">{item.contract.estate.category} · {item.contract.estate.resource_class}</span><h2>{identity(item)}</h2><p>{item.description}</p>
        <p>Actief model: <strong>{serving?.model ?? "geen"}</strong>{serving?.revision ? ` · ${serving.revision.slice(0, 12)}…` : ""}</p>
        <p>Gedeclareerde stabiliteit: {item.contract.estate.stability}</p><button aria-pressed={selected === identity(item)} onClick={() => setSelection({ targetDeploymentId, contractIdentity: identity(item) })}>Bekijk {identity(item)}</button>
      </article>;
    })}</section>
    {record ? <ContractDetails key={identity(record)} record={record} deployments={deployments} estate={estate.find(item => item.capability === record.key && item.version === record.version)} initialDeploymentId={targetDeployment?.capability === record.key && targetDeployment.contract_version === record.version ? targetDeployment.id : undefined} />
      : <div className="state-card">Kies een exact contract en een exacte versie. Een ontbrekende selectie schakelt nooit over naar een ander contract.</div>}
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
  if (contract.capability !== record.key || contract.version !== record.version) return <p role="alert">De identiteit van de declaratie is inconsistent. Contractdetails zijn niet beschikbaar.</p>;
  return <section aria-label={`Details van ${identity(record)}`} className="capability-stack">
    <article className="panel"><span className="eyebrow">Huidige modeltoegang</span><h2>Details van {identity(record)}</h2><p>{contract.estate.purpose}</p>
      <dl><Fact label="Actief model" value={estate?.model} /><Fact label="Actieve revisie" value={estate?.revision} /><Fact label="Huidige stabiele deployment" value={estate?.current_deployment_id} />
        <Fact label="Operationele status (landschap)" value={estate?.operational_state} /><Fact label="Evaluatiestatus (landschap)" value={estate?.evaluation_state} /><Fact label="Waargenomen afnemers" value={estate?.consumers?.join(", ")} />
      </dl><p>Projecten roepen de stabiele capability-naam aan. Deze operatorweergave toont het concrete model en de revisie achter die route, zodat modelwissels controleerbaar blijven zonder modelidentiteit in applicatiecode te laten lekken.</p>
    </article>
    <article className="panel"><span className="eyebrow">Gedeclareerd contract</span><h3>Stabiel applicatiecontract</h3><dl><Fact label="Invoermodaliteiten" value={contract.modalities.input.join(", ")} /><Fact label="Uitvoermodaliteiten" value={contract.modalities.output.join(", ")} />
        <Fact label="Upgradeklasse" value={contract.upgrade_class} /><Fact label="Gedeclareerde afnemers" value={contract.estate.consumers.join(", ") || "geen gedeclareerd"} />
        <Fact label="Gedeclareerde stabiliteit" value={contract.estate.stability} /><Fact label="Resourceklasse" value={contract.estate.resource_class} />
      </dl><p>Declaraties beschrijven het contract. Deploymentrecords en lokaal validatiebewijs bepalen het waargenomen gedrag en de toestemming voor productie.</p>
      {contract.vector ? <section aria-label="Gedeclareerd vectorcontract"><h3>Gedeclareerd vectorcontract</h3><dl><Fact label="Gedeclareerde dimensie" value={contract.vector.dimensionality} /><Fact label="Gedeclareerde normalisatie" value={contract.vector.normalized} /><Fact label="Compatibiliteit tussen deployments gedeclareerd" value={contract.vector.cross_deployment_compatible} /></dl><p>Gelijke dimensies bewijzen geen compatibele vectorruimtes. Identiteitswijzigingen vereisen de gedeclareerde upgradeprocedure.</p></section> : null}
    </article>
    <section className="grid-two"><article className="panel"><h3>SLO-doelen</h3><p>Dit zijn gedeclareerde doelen. Het zijn geen gemeten latentie, beschikbaarheid of gezondheid.</p><dl><Fact label="Doel p95-latentie (ms)" value={contract.slo.latency_p95_ms} /><Fact label="Doel beschikbaarheid (%)" value={contract.slo.availability_percent} /><Fact label="Doel maximale gelijktijdigheid" value={contract.slo.max_concurrency} /></dl></article>
      <article className="panel"><h3>Privacy en resourcerichtlijnen</h3><dl><Fact label="Privacyclassificatie" value={contract.privacy.classification} /><Fact label="Opslag toegestaan" value={contract.privacy.allow_persistence} /><Fact label="Payload-logging toegestaan" value={contract.privacy.allow_logging_payloads} /><Fact label="Uitgaand netwerkverkeer toegestaan" value={contract.privacy.allow_network_egress} /><Fact label="Versneller vereist" value={contract.resources.accelerator_required} /><Fact label="Gedeclareerd minimum VRAM (MB)" value={contract.resources.minimum_vram_mb} /><Fact label="CPU-terugvaloptie toegestaan" value={contract.resources.cpu_fallback_allowed} /><Fact label="Standaardresidentie" value={contract.default_residency} /><Fact label="Prioriteit" value={contract.production_priority} /><Fact label="Terugvaloptie toegestaan" value={contract.fallback.allowed} /><Fact label="Terugvalmodus" value={contract.fallback.mode} /><Fact label="Terugval-capability" value={contract.fallback.capability} /></dl></article></section>
    <article className="panel"><h3>Deploymentrecords voor {identity(record)}</h3><p>Kies een exact record om het technische koppelingsbewijs te bekijken. De huidige stabiele deployment is expliciet gemarkeerd; geen enkel record wordt gekozen op basis van volgorde.</p>
      {!bindings.length ? <p>Er zijn geen deploymentrecords voor deze exacte contractversie.</p> : <div className="project-grid">{bindings.map(item => <article className="project-card" key={item.id}><span className="eyebrow">{item.id === estate?.current_deployment_id ? "Huidig stabiel" : `RECORD ${item.channel.toUpperCase()}`}</span><h4>{item.id}</h4><dl><Fact label="Kanaal" value={item.channel} /><Fact label="Status" value={item.status} /><Fact label="Productievlag" value={item.production} /><Fact label="Gemelde gezondheid" value={item.health_status} />{item.id === estate?.current_deployment_id ? <Fact label="Model" value={estate?.model} /> : null}</dl><button aria-pressed={selectedDeployment === item.id} onClick={() => setDeploymentSelection({ targetDeploymentId: initialDeploymentId, deploymentId: item.id })}>Bekijk deployment {item.id}</button></article>)}</div>}
    </article>
    {selected ? <DeploymentDetails deployment={selected} /> : <p role="status">Kies een deployment-ID. Ontbrekende of verwijderde records vallen nooit terug op een andere koppeling.</p>}
  </section>;
}
function DeploymentDetails({ deployment: item }: { deployment: CapabilityDeployment }) {
  return <article className="panel" aria-label={`Deploymentdetails ${item.id}`}><span className="eyebrow">Exact deploymentrecord</span><h3>{item.id}</h3><dl>
    <Fact label="ID kandidaat" value={item.deployment_candidate_id} /><Fact label="ID artefactset" value={item.artifact_set_id} /><Fact label="ID runtimeprofiel" value={item.runtime_profile_id} /><Fact label="ID rekennode" value={item.compute_node_id} /><Fact label="ID productiegoedkeuring" value={item.production_approval_id} /><Fact label="ID uitvoeringsgoedkeuring" value={item.execution_approval_id} />
    <Fact label="ID runtimeprobe" value={item.provenance.runtime_probe_id} /><Fact label="ID compatibiliteitsbeoordeling" value={item.provenance.compatibility_assessment_id} /><Fact label="Configuratie-vingerafdruk" value={item.config_fingerprint} />
    <Fact label="Residentiestatus" value={item.residency?.state} /><Fact label="Actieve aanvragen" value={item.residency?.active_requests} /><Fact label="Gemeten aantal ladingen" value={item.residency?.load_count} /><Fact label="Gemeten resident bytes" value={item.residency?.measured_resident_vram_bytes} />
    <Fact label="ID resource-envelope" value={item.resource_envelope?.id} /><Fact label="ID envelope-probe" value={item.resource_envelope?.runtime_probe_id} /><Fact label="Vereiste VRAM-bytes in envelope" value={item.resource_envelope?.required_vram_bytes} /><Fact label="Envelope verouderd" value={item.resource_envelope?.stale} /><Fact label="Reden envelope verouderd" value={item.resource_envelope?.stale_reason} />
    <Fact label="ID embeddingruimte" value={item.embedding_space?.id} />
    {item.embedding_space ? <><Fact label="Embedding-identiteitsdigest" value={item.embedding_space.identity_digest} /><Fact label="Embeddingdimensie" value={item.embedding_space.dimension} /><Fact label="Embedding genormaliseerd" value={item.embedding_space.normalized} /><Fact label="Embedding-migratieklasse" value={item.embedding_space.migration_class} /></> : null}
  </dl><p>Goedkeuringsverwijzingen identificeren geregistreerd bewijs; ze stellen niet zelfstandig de huidige toestemming of een geslaagde kwalificatie vast.</p></article>;
}
function Fact({ label, value }: { label: string; value?: unknown }) {
  const text = typeof value === "boolean" ? (value ? "ja" : "nee") : typeof value === "number" && Number.isFinite(value) ? String(value) : typeof value === "string" && value.length ? value : "onbekend";
  return <div className="evidence-row"><dt>{label}</dt><dd>{text}</dd></div>;
}
