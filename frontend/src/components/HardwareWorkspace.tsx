import { useEffect, useState } from "react";
import { Database, Plus, RefreshCw } from "lucide-react";

import { api, ApiError, operatorCredentialReference } from "../lib/api";
import { NodeEnrollmentWizard } from "./NodeEnrollmentWizard";
import { formatDateTime, formatDecimal } from "../lib/format";
import type {
  AcceleratorState, HardwareState, NodeDecommissionPreview,
  NodeDecommissionRecordCount, NodeDecommissionResult, NodeLifecyclePreview, NodeState, ObservedValue,
} from "../types";

const LIVENESS_LABELS: Record<NodeState["liveness"], string> = { online: "online", stale: "verouderd", offline: "offline", disabled: "uitgeschakeld", decommissioned: "buiten gebruik" };
const AGENT_HEALTH_LABELS: Record<NodeState["agent_health"], string> = { healthy: "In orde", incompatible: "Incompatibel", revoked: "Ingetrokken", unknown: "onbekend" };

type Props = { hardware: HardwareState | null; role: "viewer" | "operator" | "admin"; supportedProtocolVersions?: number[]; targetNodeId?: string | null; onNavigate: (key: string, deepLink?: string) => void; onChanged: (hardware: HardwareState) => void; onError: (message: string | null) => void };

export function HardwareWorkspace({ hardware, role, supportedProtocolVersions = [], targetNodeId, onNavigate, onChanged, onError }: Props) {
  const [refreshing, setRefreshing] = useState(false);
  const [enrolling, setEnrolling] = useState(false);
  useEffect(() => {
    if (role !== "admin") setEnrolling(false);
  }, [role]);
  const node = targetNodeId ? hardware?.nodes.find((item) => item.id === targetNodeId) ?? null : null;
  const targetMissing = Boolean(targetNodeId && !hardware?.nodes.some((item) => item.id === targetNodeId));

  function selectNode(id: string) {
    onNavigate("nodes", `#/nodes/${encodeURIComponent(id)}`);
  }
  function showNodes() {
    onNavigate("nodes", "#/advanced/nodes");
  }

  async function refresh() {
    if (refreshing) return;
    setRefreshing(true); onError(null);
    try { onChanged(await api.refreshHardware()); }
    catch (cause) { onError(cause instanceof Error ? cause.message : "Hardware kon niet worden vernieuwd."); }
    finally { setRefreshing(false); }
  }

  if (node) return <NodeDetail key={node.id} node={node} role={role} onBack={showNodes} onChanged={async () => onChanged(await api.hardware())} onError={onError} />;

  return <div className="hardware-stack">
    <section className="simple-intro">
      <div><span className="eyebrow">Hardware</span><h2>Rekennodes en GPU's</h2><p>Beheer nodeidentiteit, accelerators, live metingen en scheduler-geschiktheid.</p></div>
      <div className="onboarding-actions">{role === "admin" ? <button onClick={() => setEnrolling((value) => !value)}><Plus size={15} />Node inschrijven</button> : <span role="note">Alleen beheerders kunnen rekennodes inschrijven.</span>}<button onClick={() => void refresh()} disabled={refreshing}><RefreshCw size={15} className={refreshing ? "spin" : ""} />{refreshing ? "Vernieuwen…" : "Vernieuwen"}</button></div>
    </section>
    {targetMissing ? <p role="status">Node {targetNodeId} staat niet in de geladen hardware-index. Er is geen andere node geselecteerd.</p> : null}
    {enrolling && role === "admin" ? <NodeEnrollmentWizard onClose={() => setEnrolling(false)} onHardwareChanged={onChanged} onError={onError} supportedProtocolVersions={supportedProtocolVersions} /> : null}
    {!hardware?.nodes.length ? <EmptyState>Er zijn geen rekennodes geregistreerd.</EmptyState> : <section className="node-grid">
      {hardware.nodes.map((item) => {
        const gpu = item.accelerators[0];
        return <button className="node-card panel" key={item.id} onClick={() => selectNode(item.id)}>
          <div className="panel-header"><div><span className="eyebrow">{item.observation_source.replaceAll("_", " ")}</span><h2>{item.display_name}</h2></div><Liveness state={item.liveness} /></div>
          <div className="property-grid compact"><Property label="Host" value={item.hostname} /><Property label="Rol" value={item.role ?? "niet ingesteld"} /><Property label="Agent" value={item.agent_version ?? "niet gerapporteerd"} /><Property label="Heartbeat" value={formatAge(item.last_heartbeat_at)} /><Property label="CPU / RAM" value={`${formatObserved(item.cpu_model)} · ${formatObservedBytes(item.total_ram_bytes)}`} /></div>
          <div className="node-card-footer"><span>{gpu ? `${gpu.name} · ${formatObservedBytes(gpu.total_vram_bytes)}` : "Geen accelerator"}</span><span>{eligibility(item).join(" · ") || "niet scheduler-geschikt"}</span></div>
        </button>;
      })}
    </section>}
  </div>;
}

function NodeDetail({ node, role, onBack, onChanged, onError }: { node: NodeState; role: "viewer" | "operator" | "admin"; onBack: () => void; onChanged: () => Promise<void>; onError: (message: string | null) => void }) {
  return (
    <div className="hardware-stack">
      <div className="hardware-toolbar"><button onClick={onBack}>← Alle nodes</button><Liveness state={node.liveness} /></div>
      {node.last_connection_error ? <div className="error-banner"><strong>Waarschuwing uit agentrapport</strong><span>{node.last_connection_error}</span></div> : null}
      <article className="panel hardware-node">
        <div className="panel-header"><div><span className="eyebrow">Node {node.id}</span><h2>{node.hostname}</h2></div><span className={`status-chip ${node.status}`}>{node.status}</span></div>
        <div className="property-grid">
          <Property label="Bron" value={node.observation_source.replaceAll("_", " ")} />
          <Property label="Omgeving" value={node.environment ?? "onbekend"} />
          <Property label="OS / architectuur" value={`${node.os_name ?? "onbekend"} / ${node.architecture ?? "onbekend"}`} />
          <Property label="Agentstatus" value={AGENT_HEALTH_LABELS[node.agent_health] ?? node.agent_health} />
          <Property label="Beheerstatus" value={node.enabled ? "Ingeschakeld" : "Uitgeschakeld"} />
          <Property label="Heartbeat" value={formatAge(node.last_heartbeat_at)} />
          <Property label="Inventarisleeftijd" value={formatSeconds(node.inventory_age_seconds)} />
          <Property label="Telemetrieleeftijd" value={formatSeconds(node.telemetry_age_seconds)} />
          <Property label="CPU" value={formatObserved(node.cpu_model)} />
          <Property label="RAM" value={`${formatObservedBytes(node.available_ram_bytes)} vrij / ${formatObservedBytes(node.total_ram_bytes)}`} />
        </div>
        <div className="tags">
          {Object.entries(node.labels).map(([key, value]) => <code key={key}>{key}={String(value)}</code>)}
          {eligibility(node).map((item) => <code key={item}>{item}</code>)}
        </div>
        <div className="accelerator-grid">
          {node.accelerators.length ? node.accelerators.map((gpu) => <GpuCard key={gpu.id} gpu={gpu} />) : <EmptyState>Geen NVIDIA-accelerator gedetecteerd.</EmptyState>}
        </div>
        <div className="storage-list">
          {node.storage.map((disk) => <div key={disk.id}><strong>{disk.purpose}</strong><code>{disk.path}</code><span>{formatObservedBytes(disk.free_bytes)} vrij / {formatObservedBytes(disk.total_bytes)}</span></div>)}
        </div>
      </article>
      {role === "admin"
        ? <NodeLifecyclePanel node={node} onChanged={onChanged} />
        : <p className="node-admin-boundary" role="note">Levenscyclusacties van een node zijn beperkt tot beheerders.</p>}
      {role === "admin"
        ? <NodeCredentialRecoveryPanel node={node} onChanged={onChanged} />
        : <p className="node-admin-boundary" role="note">Credentialherstel is beperkt tot beheerders.</p>}
      {role === "admin"
        ? <NodeDecommissionPanel node={node} onChanged={onChanged} onError={onError} />
        : <p className="node-admin-boundary" role="note">Een node decommissionen is beperkt tot beheerders.</p>}
    </div>
  );
}

function NodeLifecyclePanel({ node, onChanged }: { node: NodeState; onChanged: () => Promise<void> }) {
  const sessionCredential = operatorCredentialReference();
  const [adminToken, setAdminToken] = useState(sessionCredential);
  const [preview, setPreview] = useState<NodeLifecyclePreview | null>(null);
  const [operator, setOperator] = useState("");
  const [reason, setReason] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const targetEnabled = !node.enabled;

  useEffect(() => {
    setPreview(null);
    setConfirmation("");
  }, [node.enabled, node.generation]);

  async function reviewImpact() {
    if (busy || !adminToken) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const reviewed = await api.previewNodeLifecycle(node.id, targetEnabled, adminToken);
      if (reviewed.current_enabled !== node.enabled || reviewed.node_generation !== node.generation) {
        setPreview(null);
        setError("De nodestatus is gewijzigd tijdens het laden van de impactcontrole. Vernieuw de node en controleer opnieuw.");
        return;
      }
      setPreview(reviewed);
      setConfirmation("");
    } catch (cause) {
      setPreview(null);
      setError(cause instanceof Error ? cause.message : "Impactcontrole van de nodelevenscyclus is mislukt.");
    } finally {
      setBusy(false);
    }
  }

  async function applyChange() {
    if (
      busy || !preview?.can_apply || !adminToken ||
      preview.current_enabled !== node.enabled || preview.node_generation !== node.generation ||
      confirmation !== preview.persisted_identity || !operator.trim() || reason.trim().length < 10
    ) return;

    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const changed = await api.changeNodeLifecycle(node.id, {
        target_enabled: preview.target_enabled,
        expected_generation: preview.node_generation,
        dependency_digest: preview.dependency_digest,
        operator: operator.trim(),
        reason: reason.trim(),
        confirmation,
      }, adminToken);
      setPreview(null);
      setConfirmation("");
      setNotice(changed.enabled
        ? "Node ingeschakeld. Hij blijft offline tot een nieuwe geauthenticeerde heartbeat; protocol en gezondheid zijn nog niet geverifieerd."
        : "Node uitgeschakeld. Hij weigert agent-heartbeats tot een beheerder hem weer inschakelt.");
      try {
        await onChanged();
      } catch {
        setError("De levenscyclus-wijziging is gelukt, maar de nodestatus kon niet worden vernieuwd. Vernieuw voordat je nog een actie uitvoert.");
      }
    } catch (cause) {
      setPreview(null);
      if (cause instanceof ApiError && cause.status === 409) {
        setError("Nodestatus of afhankelijkheden zijn na de controle gewijzigd. De overgang is niet opnieuw geprobeerd; vernieuw de status en controleer de impact opnieuw.");
        try { await onChanged(); } catch { /* Keep the fail-closed message if the refresh also fails. */ }
      } else if (!(cause instanceof ApiError) || cause.status >= 500) {
        setError("De uitkomst van het verzoek is onzeker. Vernieuw de nodestatus en controleer de audit-tijdlijn voordat je nog een levenscyclusactie uitvoert.");
        try { await onChanged(); } catch { /* The error above already directs the operator to reconcile state. */ }
      } else {
        setError(cause.message);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel node-lifecycle-panel">
      <span className="eyebrow">Nodelevenscyclus · alleen beheerders</span>
      <h2>{node.decommissioned_at ? "Node-identiteit is definitief" : "Node in- of uitschakelen"}</h2>
      {node.decommissioned_at ? (
        <p>Een gedecommissioneerde node kan niet worden ingeschakeld. Herstel vereist een aparte identiteit en een geauditeerde inschrijving.</p>
      ) : (
        <>
          <p>Uitschakelen blokkeert nieuwe agent-heartbeats en nieuw werk. Actieve deployments, taken, leases, verzoeken, probes en andere afhankelijkheden moeten eerst zijn afgehandeld. Na inschakelen blijft een externe node offline tot hij een nieuwe geauthenticeerde heartbeat stuurt.</p>
          {error ? <div className="error-banner" role="alert"><strong>Nodelevenscyclus</strong><span>{error}</span></div> : null}
          {notice ? <p className="node-lifecycle-notice" role="status">{notice}</p> : null}
          {!sessionCredential ? <label>Admin-API-sleutel<input type="password" autoComplete="off" value={adminToken} onChange={(event) => setAdminToken(event.target.value)} /></label> : null}
          <button onClick={() => void reviewImpact()} disabled={busy || !adminToken}>
            {busy ? "Controleren…" : `Impact van ${targetEnabled ? "inschakelen" : "uitschakelen"} controleren`}
          </button>
          {preview ? <div className="node-lifecycle-preview" aria-live="polite">
            <div className={`decommission-verdict ${preview.can_apply ? "safe" : "blocked"}`}>
              <strong>{preview.can_apply ? "Geen blokkerende afhankelijkheden gevonden" : `${preview.blockers.length} blokkering(en)`}</strong>
              <span>{preview.current_enabled ? "Ingeschakeld" : "Uitgeschakeld"} · liveness {LIVENESS_LABELS[preview.current_liveness] ?? preview.current_liveness} · generatie {preview.node_generation}</span>
            </div>
            {preview.blockers.length ? <ul className="node-lifecycle-blockers">
              {preview.blockers.map((blocker) => <li key={`${blocker.code}-${blocker.record_type}`}>
                <strong>{blocker.code.replaceAll("_", " ")} · {blocker.count}</strong><span>{blocker.message}</span>
              </li>)}
            </ul> : null}
            {preview.target_enabled && preview.agent_evidence_after_enable === "awaiting_fresh_authenticated_heartbeat"
              ? <p className="node-admin-boundary">Agentcredential, protocol en gezondheid blijven onbekend tot een nieuwe geauthenticeerde heartbeat is geaccepteerd.</p>
              : null}
            {preview.can_apply ? <div className="node-lifecycle-confirmation">
              <label>Identiteit van de operator<input value={operator} onChange={(event) => setOperator(event.target.value)} /></label>
              <label>Reden voor de wijziging<textarea value={reason} onChange={(event) => setReason(event.target.value)} /></label>
              <label>Typ de persistente node-identiteit <code>{preview.persisted_identity}</code><input value={confirmation} onChange={(event) => setConfirmation(event.target.value)} autoComplete="off" /></label>
              <button onClick={() => void applyChange()} disabled={busy || !operator.trim() || reason.trim().length < 10 || confirmation !== preview.persisted_identity}>
                {busy ? "Toepassen…" : `${preview.target_enabled ? "Inschakelen" : "Uitschakelen"} bevestigen`}
              </button>
            </div> : <p className="node-admin-boundary">Los elke blokkering op en controleer daarna de impact opnieuw. Vanuit deze controle is geen overgang beschikbaar.</p>}
          </div> : null}
        </>
      )}
    </section>
  );
}

function NodeCredentialRecoveryPanel({ node, onChanged }: { node: NodeState; onChanged: () => Promise<void> }) {
  const sessionCredential = operatorCredentialReference();
  const [adminToken, setAdminToken] = useState(sessionCredential);
  const [confirmation, setConfirmation] = useState("");
  const [credential, setCredential] = useState<string | null>(null);
  const [credentialId, setCredentialId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const [rotationSucceeded, setRotationSucceeded] = useState(false);
  const [rotationUncertain, setRotationUncertain] = useState(false);

  async function rotate() {
    if (busy || confirmation.trim() !== node.id || !adminToken) return;
    setBusy(true);
    setLocalError(null);
    try {
      const issued = await api.rotateNodeCredential(node.id, adminToken);
      if (issued.node_id !== node.id || !issued.node_credential || !issued.credential_id) {
        setRotationUncertain(true);
        setLocalError("Er is geen credential geaccepteerd voor deze node. Het API-antwoord kwam niet overeen met het verzoek, dus de rotatie is mogelijk op een andere identiteit voltooid. Controleer eerst de audit-tijdlijn en de nodestatus. Als het geheim verloren ging na een voltooide rotatie, start dan alleen een nieuwe bevestigde rotatie wanneer een beheerder de vervanging kan installeren; ga er niet van uit dat de oude credential nog werkt.");
        setAdminToken(sessionCredential);
        return;
      }
      setRotationSucceeded(true);
      setCredential(issued.node_credential);
      setCredentialId(issued.credential_id);
      setAdminToken(sessionCredential);
      setConfirmation("");
    } catch (cause) {
      const ambiguous = !(cause instanceof ApiError && cause.status < 500);
      setRotationUncertain(ambiguous);
      if (ambiguous) setAdminToken(sessionCredential);
      setLocalError(ambiguous
        ? "Er is geen credential teruggekomen. Het verzoek heeft de rotatie mogelijk voltooid voordat het antwoord verloren ging. Controleer de audit-tijdlijn op NODE_CREDENTIAL_ROTATED en bekijk eerst de nodestatus. Als het geheim verloren ging na een voltooide rotatie, start dan alleen een nieuwe bevestigde rotatie wanneer een beheerder de vervanging kan installeren; ga er niet van uit dat de oude credential nog werkt."
        : cause instanceof Error ? cause.message : "Rotatie van de nodecredential is geweigerd.");
    } finally {
      setBusy(false);
    }
  }

  async function refreshAfterInstall() {
    if (busy || !rotationSucceeded) return;
    setCredential(null);
    setCredentialId(null);
    setBusy(true);
    setLocalError(null);
    try {
      await onChanged();
    } catch {
      setLocalError("De rotatie is gelukt en deze weergave heeft de eenmalige waarde gewist, maar de nodestatus kon niet worden vernieuwd. Controleer de publicatie en de audit-tijdlijn voordat je een nieuwe rotatie overweegt.");
    } finally {
      setBusy(false);
    }
  }

  if (node.observation_source !== "remote_agent") {
    return (
      <section className="panel node-recovery-panel">
        <span className="eyebrow">Credentialherstel</span><h2>Credential van externe agent</h2>
        <p>Deze node wordt lokaal geobserveerd en heeft geen credential van een externe agent om te roteren.</p>
      </section>
    );
  }
  if (node.decommissioned_at) {
    return (
      <section className="panel node-recovery-panel">
        <span className="eyebrow">Credentialherstel</span><h2>Node-identiteit is definitief</h2>
        <p>Een gedecommissioneerde node kan geen vervangende credential krijgen. Volg het noderecovery-runbook voor een andere identiteit.</p>
      </section>
    );
  }

  return (
    <section className="panel node-recovery-panel">
      <span className="eyebrow">Credentialherstel · alleen beheerders</span>
      <h2>Nodecredential roteren</h2>
      <p>De huidige credential wordt direct ingetrokken. De agent kan niet publiceren tot je dit nieuwe geheim installeert in <code>/data/state/node-credential</code> en de agent opnieuw aanmaakt. Gebruik dit alleen als de huidige credential mogelijk kwijt of gecompromitteerd is.</p>
      {!node.enabled ? <p className="node-admin-boundary" role="note">Deze node is uitgeschakeld. Rotatie schakelt hem niet in; daarvoor is een aparte levenscyclusactie van een beheerder nodig voordat hij kan publiceren.</p> : null}
      {localError ? <div className="error-banner" role="alert"><strong>Credentialrotatie</strong><span>{localError}</span></div> : null}
      {rotationUncertain ? <p className="node-admin-boundary">De uitkomst van de rotatie is onzeker. Bekijk de audit-tijdlijn en de nodestatus voordat je een nieuwe rotatiepoging start.</p> : null}
      {credential ? (
        <div className="node-credential-reveal" aria-live="polite">
          <label>Eenmalige nodecredential<textarea aria-label="Eenmalige nodecredential" readOnly autoComplete="off" spellCheck={false} rows={3} value={credential} /></label>
          <p>Credential-ID: <code>{credentialId}</code>. Sla het geheim nu op in het beveiligde statusbestand van de agent. Het kan niet opnieuw worden opgehaald nadat je deze weergave verbergt.</p>
          <button onClick={() => { setCredential(null); setCredentialId(null); }}>Verbergen en credential wissen</button>
          <button onClick={() => void refreshAfterInstall()} disabled={busy}>{busy ? "Vernieuwen…" : "Ik heb de vervanging geïnstalleerd — wissen en status vernieuwen"}</button>
        </div>
      ) : rotationSucceeded ? (
        <div className="node-credential-reveal" aria-live="polite">
          <p>Het vervangende geheim is uit deze weergave gewist. Als het niet eerst is geïnstalleerd, kan de agent niet publiceren; roteer niet opnieuw voordat de audit en het herstelplan zijn bekeken.</p>
          <button onClick={() => void refreshAfterInstall()} disabled={busy}>{busy ? "Vernieuwen…" : "Nodestatus vernieuwen"}</button>
        </div>
      ) : rotationUncertain ? null : (
        <div className="node-recovery-form">
          {!sessionCredential ? <label>Admin-API-sleutel<input type="password" autoComplete="off" value={adminToken} onChange={(event) => setAdminToken(event.target.value)} /></label> : null}
          <label>Bevestig door de node-ID in te voeren <code>{node.id}</code><input autoComplete="off" value={confirmation} onChange={(event) => setConfirmation(event.target.value)} /></label>
          <button onClick={() => void rotate()} disabled={busy || !adminToken || confirmation.trim() !== node.id}>{busy ? "Roteren…" : "Nodecredential roteren"}</button>
        </div>
      )}
    </section>
  );
}

function NodeDecommissionPanel({ node, onChanged, onError }: { node: NodeState; onChanged: () => Promise<void>; onError: (message: string | null) => void }) {
  const sessionCredential = operatorCredentialReference();
  const [adminToken, setAdminToken] = useState(sessionCredential);
  const [operator, setOperator] = useState("");
  const [reason, setReason] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [preview, setPreview] = useState<NodeDecommissionPreview | null>(null);
  const [result, setResult] = useState<NodeDecommissionResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const [idempotencyKey] = useState(() => `node-decommission:${node.id}:${Date.now()}`);

  async function loadPreview() {
    setBusy(true); setLocalError(null); onError(null);
    try { setPreview(await api.previewNodeDecommission(node.id, adminToken)); setResult(null); }
    catch (cause) { setLocalError(cause instanceof Error ? cause.message : "Decommission-preview is mislukt."); }
    finally { setBusy(false); }
  }
  async function execute() {
    if (!preview?.safe) return;
    setBusy(true); setLocalError(null); onError(null);
    try {
      const completed = await api.decommissionNode(node.id, { expected_generation: preview.node_generation, preview_digest: preview.dependency_digest, idempotency_key: idempotencyKey, operator, reason, confirmation }, adminToken);
      setResult(completed); setAdminToken(""); await onChanged();
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Node decommission is mislukt.";
      setLocalError(message); if (cause instanceof ApiError && cause.code === "decommission_preview_stale") setPreview(null);
    } finally { setBusy(false); }
  }

  if (node.decommissioned_at || result) return <section className="panel danger-zone decommission-complete"><span className="eyebrow">Definitief uit dienst</span><h2>Node gedecommissioneerd</h2><p>Oude credentials zijn ingetrokken en deze identiteit kan niet automatisch terug online komen.</p><div className="property-grid compact"><Property label="Wanneer" value={formatDateTime(result?.decommissioned_at ?? node.decommissioned_at!)} /><Property label="Operator" value={(node.decommissioned_by ?? operator) || "zie audit"} /><Property label="Operatie" value={result?.operation_id ?? "zie geschiedenis"} /><Property label="Reden" value={(node.decommission_reason ?? reason) || "zie audit"} /></div></section>;
  return (
    <section className="panel danger-zone">
      <span className="eyebrow">Gevaarzone · gecontroleerde lifecycle</span>
      <h2>Deze node decommissionen</h2>
      <p>Dit is geen gewone delete. Eerst wordt gecontroleerd of workloads, residentie, leases, goedkeuringen, migraties of productie nog van deze node afhangen.</p>
      {localError ? <div className="error-banner" role="alert"><strong>Decommission geweigerd</strong><span>{localError}</span></div> : null}
      <div className="decommission-form">
        {!sessionCredential ? <label>API-sleutel operator<input type="password" autoComplete="off" value={adminToken} onChange={(event) => setAdminToken(event.target.value)} /></label> : null}
        <label>Operatoridentiteit<input value={operator} onChange={(event) => setOperator(event.target.value)} /></label>
        <label className="wide">Reden<textarea value={reason} onChange={(event) => setReason(event.target.value)} /></label>
        <button onClick={() => void loadPreview()} disabled={busy || !adminToken}>{busy ? "Controleren…" : "Impact controleren"}</button>
      </div>
      {preview ? <div className="decommission-preview" aria-live="polite">
        <div className={`decommission-verdict ${preview.safe ? "safe" : "blocked"}`}><strong>{preview.safe ? "Veilig om te decommissionen" : `${preview.blockers.length} blokkering(en)`}</strong><span>Generatie {preview.node_generation} · bewijs {preview.dependency_digest.slice(0, 12)}…</span></div>
        {preview.blockers.length ? <div className="decommission-blockers"><h3>Blokkerende afhankelijkheden</h3>{preview.blockers.map((blocker) => <article key={`${blocker.code}-${blocker.record_type}`}><strong>{blocker.code.replaceAll("_", " ")}</strong><span>{blocker.message}</span><code>{blocker.record_type} · {blocker.count}</code></article>)}</div> : null}
        <div className="decommission-columns"><DecommissionCounts title="Wordt geraakt" rows={preview.cleanup} /><DecommissionCounts title="Historisch bewijs blijft behouden" rows={preview.preserved} /></div>
        {preview.safe ? <div className="decommission-confirmation"><label>Typ <code>{preview.persisted_identity}</code>, <code>{preview.hostname}</code> of <code>{preview.display_name}</code> om te bevestigen<input value={confirmation} onChange={(event) => setConfirmation(event.target.value)} autoComplete="off" /></label><button className="danger-action" onClick={() => void execute()} disabled={busy || operator.trim().length === 0 || reason.trim().length < 10 || ![preview.persisted_identity, preview.hostname, preview.display_name].includes(confirmation)}>{busy ? "Decommissionen…" : "Node definitief decommissionen"}</button></div> : null}
      </div> : null}
    </section>
  );
}

function DecommissionCounts({ title, rows }: { title: string; rows: NodeDecommissionRecordCount[] }) { return <div><h3>{title}</h3><dl>{rows.map((row) => <div key={`${row.record_type}-${row.action}`}><dt>{row.record_type.replaceAll("_", " ")}</dt><dd>{row.count} · {row.action.replaceAll("_", " ")}</dd></div>)}</dl></div>; }
function Liveness({ state }: { state: NodeState["liveness"] }) { return <span className={`liveness ${state}`}><i />{LIVENESS_LABELS[state] ?? state}</span>; }
function eligibility(node: NodeState): string[] { return [node.production_eligible && "productie", node.lab_eligible && "lab", node.benchmark_eligible && "benchmark"].filter((value): value is string => Boolean(value)); }
function formatAge(value?: string | null): string { if (!value) return "nooit"; const seconds = Math.max(0, Math.round((Date.now() - new Date(value).getTime()) / 1000)); return `${formatSeconds(seconds)} geleden`; }
function formatSeconds(value?: number | null): string { if (value == null) return "onbekend"; if (value < 60) return `${value}s`; if (value < 3600) return `${Math.floor(value / 60)}m`; return `${Math.floor(value / 3600)}u`; }
function formatObserved<T>(observation?: ObservedValue<T> | null): string { if (!observation || observation.availability !== "known") return observation?.availability?.replaceAll("_", " ") ?? "onbekend"; return String(observation.value); }
function formatObservedBytes(observation?: ObservedValue<number> | null): string { return observation?.availability === "known" && observation.value != null ? `${formatDecimal(observation.value / 1024 ** 3, 1)} GiB` : formatObserved(observation); }
function Meter({ value }: { value?: ObservedValue<number> | null }) { const percent = value?.availability === "known" && value.value != null ? Math.max(0, Math.min(100, value.value)) : null; return <div className="meter" aria-label={percent == null ? formatObserved(value) : `${percent}%`}><span style={{ width: percent == null ? "0%" : `${percent}%` }} /></div>; }
function Property({ label, value }: { label: string; value: string }) { return <div className="property"><span>{label}</span><strong>{value}</strong></div>; }
function GpuCard({ gpu }: { gpu: AcceleratorState }) {
  const compute = gpu.compute_capability_major.availability === "known" && gpu.compute_capability_minor.availability === "known" ? `${gpu.compute_capability_major.value}.${gpu.compute_capability_minor.value}` : "onbekend";
  return <div className="gpu-card"><div className="gpu-title"><div><span className="eyebrow">NVIDIA GPU</span><h3>{gpu.name}</h3><code>{gpu.device_uuid.length > 22 ? `${gpu.device_uuid.slice(0, 18)}…` : gpu.device_uuid}</code></div><span className={`status-chip ${gpu.status}`}>{gpu.status}</span></div><div className="gpu-meter-row"><span>GPU-belasting</span><strong>{gpu.telemetry ? formatObserved(gpu.telemetry.gpu_utilization_percent) + (gpu.telemetry.gpu_utilization_percent.availability === "known" ? "%" : "") : "onbekend"}</strong></div><Meter value={gpu.telemetry?.gpu_utilization_percent} /><div className="property-grid compact"><Property label="VRAM" value={`${formatObservedBytes(gpu.telemetry?.used_vram_bytes)} / ${formatObservedBytes(gpu.total_vram_bytes)}`} /><Property label="Temperatuur" value={gpu.telemetry?.temperature_c.availability === "known" ? `${gpu.telemetry.temperature_c.value} °C` : formatObserved(gpu.telemetry?.temperature_c)} /><Property label="Vermogen" value={gpu.telemetry?.power_draw_w.availability === "known" ? `${gpu.telemetry.power_draw_w.value} W` : formatObserved(gpu.telemetry?.power_draw_w)} /><Property label="Driver" value={formatObserved(gpu.driver_version)} /><Property label="Compute" value={compute} /><Property label="PCI" value={formatObserved(gpu.pci_bus_id)} /></div></div>;
}
function EmptyState({ children }: { children: string }) { return <div className="state-card"><Database size={18} />{children}</div>; }
