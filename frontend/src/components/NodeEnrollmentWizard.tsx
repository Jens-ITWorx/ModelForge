import { useEffect, useState, type FormEvent } from "react";

import { api, controlPlaneOriginForAgent, operatorCredentialReference } from "../lib/api";
import type { EnrollmentCreated, EnrollmentSummary, EnrollmentRequest, HardwareState, NodeState } from "../types";
import { formatDateTime } from "../lib/format";

const INVENTORY_MAX_AGE_SECONDS = 600;
const TELEMETRY_MAX_AGE_SECONDS = 90;
const RC_IMAGE_VERSION = "1.3.0-rc.1";
const NODE_AGENT_RELEASE_LABEL_KEYS = [
  "org.opencontainers.image.title",
  "org.opencontainers.image.description",
  "org.opencontainers.image.version",
  "org.opencontainers.image.revision",
  "org.opencontainers.image.created",
  "org.opencontainers.image.source",
  "org.opencontainers.image.vendor",
  "org.opencontainers.image.licenses",
] as const;
const OCI_LABEL_KEY_PATTERN = /^org\.opencontainers\.image\.[a-z0-9][a-z0-9_.-]*$/;
const EXPIRY_OPTIONS = [
  { value: 300, label: "5 minuten" },
  { value: 900, label: "15 minuten" },
  { value: 3600, label: "1 uur" },
  { value: 86400, label: "24 uur" },
] as const;

type StepState = "unknown" | "waiting" | "ready" | "blocked";
const STEP_STATE_LABELS: Record<StepState, string> = { unknown: "Onbekend", waiting: "Wachten", ready: "Klaar", blocked: "Geblokkeerd" };
type ReadinessStep = { key: string; label: string; state: StepState; detail: string };
type AgentImageIdentity =
  | { mode: "bundle"; reference: string; version: string; revision: string; architecture: string; labels: Record<string, string>; rootfsLayers: string[] }
  | { mode: "registry"; reference: string; digest: string };
type Props = {
  onClose: () => void;
  onHardwareChanged: (hardware: HardwareState) => void;
  onError: (message: string | null) => void;
  supportedProtocolVersions: number[];
};

export function NodeEnrollmentWizard({ onClose, onHardwareChanged, onError, supportedProtocolVersions }: Props) {
  const sessionCredential = operatorCredentialReference();
  const [adminToken, setAdminToken] = useState(sessionCredential);
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState("worker");
  const [labelsJson, setLabelsJson] = useState("{}");
  const [agentImageMode, setAgentImageMode] = useState<"bundle" | "registry">("bundle");
  const [releaseImageEntry, setReleaseImageEntry] = useState("");
  const [registryImageReference, setRegistryImageReference] = useState("");
  const controlPlaneUrl = controlPlaneOriginForAgent();
  const [expiresInSeconds, setExpiresInSeconds] = useState(900);
  const [labEligible, setLabEligible] = useState(true);
  const [benchmarkEligible, setBenchmarkEligible] = useState(false);
  const [created, setCreated] = useState<Pick<EnrollmentCreated, "id" | "expires_at"> | null>(null);
  const [oneTimeToken, setOneTimeToken] = useState<string | null>(null);
  const [enrollmentSummary, setEnrollmentSummary] = useState<EnrollmentSummary | null>(null);
  const [readinessHardware, setReadinessHardware] = useState<HardwareState | null>(null);
  const [revoked, setRevoked] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [checking, setChecking] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [localError, setLocalError] = useState<string | null>(null);

  const validatedControlPlaneUrl = validateControlPlaneUrl(controlPlaneUrl);
  const validatedAgentImage = validateAgentImageReference(agentImageMode, releaseImageEntry, registryImageReference);
  const isExpired = created !== null && Date.parse(created.expires_at) <= now;
  const effectiveSummary = revoked && created
    ? {
      id: created.id,
      created_at: enrollmentSummary?.created_at ?? created.expires_at,
      expires_at: created.expires_at,
      used_at: enrollmentSummary?.used_at ?? null,
      revoked_at: new Date(now).toISOString(),
      enrolled_node_id: enrollmentSummary?.enrolled_node_id ?? null,
    }
    : enrollmentSummary;
  const readiness = evaluateReadiness(effectiveSummary, readinessHardware, supportedProtocolVersions, now);
  const publicConfiguration = created && validatedControlPlaneUrl.ok && validatedAgentImage.ok
    ? buildPublicConfiguration(validatedControlPlaneUrl.origin, displayName, validatedAgentImage.value)
    : "";
  const startCommand = created && validatedControlPlaneUrl.ok && validatedAgentImage.ok
    ? buildStartCommand(validatedControlPlaneUrl.origin, validatedAgentImage.value)
    : "";
  const cleanupCommand = created && validatedControlPlaneUrl.ok && validatedAgentImage.ok
    ? buildCleanupCommand(validatedControlPlaneUrl.origin, validatedAgentImage.value)
    : "";

  useEffect(() => {
    if (!oneTimeToken || !created) return;
    const remainingMs = Date.parse(created.expires_at) - Date.now();
    const timer = window.setTimeout(() => {
      setOneTimeToken(null);
      setNow(Date.now());
    }, Math.max(0, remainingMs));
    return () => window.clearTimeout(timer);
  }, [created, oneTimeToken]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    setLocalError(null);
    onError(null);
    try {
      if (!validatedControlPlaneUrl.ok) throw new Error(validatedControlPlaneUrl.message);
      if (!validatedAgentImage.ok) throw new Error(validatedAgentImage.message);
      const labels = parseLabels(labelsJson);
      const request: EnrollmentRequest = {
        expires_in_seconds: expiresInSeconds,
        display_name: displayName.trim() || undefined,
        role: role.trim() || undefined,
        labels,
        production_eligible: false,
        lab_eligible: labEligible,
        benchmark_eligible: benchmarkEligible,
      };
      const response = await api.createEnrollment(request, adminToken);
      setCreated({ id: response.id, expires_at: response.expires_at });
      setOneTimeToken(response.enrollment_token);
      setEnrollmentSummary(null);
      setReadinessHardware(null);
      setRevoked(false);
      setNow(Date.now());
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "De node-inschrijving kon niet worden aangemaakt.";
      setLocalError(message);
      onError(message);
    } finally {
      setSubmitting(false);
    }
  }

  async function checkReadiness() {
    if (!created || checking) return;
    setChecking(true);
    setLocalError(null);
    onError(null);
    setOneTimeToken(null);
    setNow(Date.now());
    try {
      const [summaries, hardware] = await Promise.all([
        api.nodeEnrollments(adminToken),
        api.hardware(),
      ]);
      const summary = summaries.find((item) => item.id === created.id) ?? null;
      setEnrollmentSummary(summary);
      setReadinessHardware(hardware);
      onHardwareChanged(hardware);
      setRevoked(false);
      if (summary?.used_at || summary?.revoked_at || Date.parse(created.expires_at) <= Date.now()) {
        setOneTimeToken(null);
      }
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "De gereedheid van de node kon niet worden gecontroleerd.";
      setLocalError(message);
      onError(message);
    } finally {
      setChecking(false);
    }
  }

  async function revokeUnusedToken() {
    if (!created || revoking || enrollmentSummary?.used_at || isExpired) return;
    setRevoking(true);
    setLocalError(null);
    onError(null);
    setOneTimeToken(null);
    try {
      await api.revokeEnrollment(created.id, adminToken);
      setRevoked(true);
      setEnrollmentSummary((current) => current ? { ...current, revoked_at: new Date().toISOString() } : current);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Het inschrijvingstoken kon niet worden ingetrokken.";
      setLocalError(message);
      onError(message);
    } finally {
      setRevoking(false);
    }
  }

  if (!created) {
    return <form className="panel enrollment-panel" onSubmit={(event) => void submit(event)}>
      <span className="eyebrow">Beveiligde node-inschrijving</span>
      <div className="panel-header"><div><h2>Rekennode inschrijven</h2><p>Maak één kortlevend token voor één nodeidentiteit.</p></div><button type="button" className="icon-action" aria-label="Inschrijvingswizard sluiten" onClick={onClose}>×</button></div>
      {!sessionCredential ? <label>Admin-API-sleutel<input type="password" required value={adminToken} onChange={(event) => setAdminToken(event.target.value)} autoComplete="off" /></label> : <p className="role-note">Inschrijving wordt geautoriseerd met je geverifieerde beheerderssessie.</p>}
      <label>Weergavenaam<input value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="RC canary node" autoComplete="off" /></label>
      <label>Noderol<input value={role} onChange={(event) => setRole(event.target.value)} placeholder="worker" autoComplete="off" /></label>
      <label>Labels (JSON)<input value={labelsJson} onChange={(event) => setLabelsJson(event.target.value)} spellCheck={false} /></label>
      <fieldset className="agent-image-source">
        <legend>Bron van het Node Agent-image</legend>
        <label><input type="radio" name="agent-image-source" value="bundle" checked={agentImageMode === "bundle"} onChange={() => setAgentImageMode("bundle")} />Lokale v1.3.0-rc.1-releasebundel</label>
        <label><input type="radio" name="agent-image-source" value="registry" checked={agentImageMode === "registry"} onChange={() => setAgentImageMode("registry")} />Registry-image vastgepind op digest</label>
      </fieldset>
      {agentImageMode === "bundle" ? <>
        <label>Node Agent-imagegegevens uit het releasemanifest<textarea value={releaseImageEntry} onChange={(event) => setReleaseImageEntry(event.target.value)} rows={7} spellCheck={false} placeholder='Plak images.modelforge-node-agent uit modelforge-1.3.0-rc.1-release-manifest.json' aria-invalid={!validatedAgentImage.ok} /></label>
        <p className="role-note">Controleer eerst SHA256SUMS en laad de tar met vier images. Plak de bijbehorende manifestregel; de wizard controleert de tag, de architectuur, de exacte RootFS-lagen en elk OCI-label. Het image-ID van de buildhost wordt genegeerd, omdat Docker dat tijdens het laden kan herschrijven.</p>
      </> : <>
        <label>Exacte digest van het Node Agent-registry-image<input value={registryImageReference} onChange={(event) => setRegistryImageReference(event.target.value)} placeholder="registry.example.net/team/modelforge-node-agent@sha256:<64 hex-tekens>" autoComplete="off" aria-invalid={!validatedAgentImage.ok} /></label>
        <p className="role-note">Het gegenereerde commando haalt deze onveranderlijke digest op, controleert de lokale RepoDigest en voorkomt dat Compose een ander image ophaalt.</p>
      </>}
      {!validatedAgentImage.ok ? <p className="field-error" role="alert">{validatedAgentImage.message}</p> : null}
      <label>ModelForge-server-URL<input value={controlPlaneUrl} readOnly aria-invalid={!validatedControlPlaneUrl.ok} /></label>
      {!validatedControlPlaneUrl.ok ? <p className="field-error" role="alert">{validatedControlPlaneUrl.message}</p> : <p className="role-note">Dit is vergrendeld op de huidige API-origin van de Console. De node moet deze HTTPS-origin kunnen bereiken; HTTP wordt alleen geaccepteerd voor lokale ontwikkeling (localhost).</p>}
      <label>Inschrijvingstoken verloopt over<select value={expiresInSeconds} onChange={(event) => setExpiresInSeconds(Number(event.target.value))}>{EXPIRY_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>
      <div className="eligibility-options"><label><input type="checkbox" checked={labEligible} onChange={(event) => setLabEligible(event.target.checked)} />Geschikt voor lab</label><label><input type="checkbox" checked={benchmarkEligible} onChange={(event) => setBenchmarkEligible(event.target.checked)} />Geschikt voor benchmark</label></div>
      <p className="role-note">Productiegeschiktheid is vergrendeld voor RC-inschrijving. Een canary moet eerst een aparte acceptatie doorstaan voordat een beheerder de geschiktheid kan wijzigen.</p>
      {localError ? <div className="error-banner" role="alert"><strong>Inschrijving is niet aangemaakt</strong><span>{localError}</span></div> : null}
      <div className="form-actions"><button type="button" onClick={onClose}>Annuleren</button><button type="submit" disabled={submitting || !adminToken || !validatedControlPlaneUrl.ok || !validatedAgentImage.ok}>{submitting ? "Aanmaken…" : "Inschrijvingstoken aanmaken"}</button></div>
    </form>;
  }

  return <section className="panel enrollment-panel" aria-labelledby="enrollment-result-title">
    <span className="eyebrow">Eenmalige inschrijving</span>
    <div className="panel-header"><div><h2 id="enrollment-result-title">De node-agent configureren</h2><p>Inschrijvings-ID <code>{created.id}</code></p></div><button type="button" className="icon-action" aria-label="Inschrijvingswizard sluiten" onClick={onClose}>×</button></div>
    <p>Het token wordt één keer getoond en blijft alleen in het geheugen van de component. Het verloopt {formatDateTime(created.expires_at)} en wordt verbruikt door de eerste geslaagde inschrijving.</p>
    {oneTimeToken && !isExpired ? <label>Eenmalig inschrijvingstoken<code className="secret-output" aria-label="Eenmalig inschrijvingstoken">{oneTimeToken}</code></label> : <p className="role-note">Het eenmalige token is gewist. Het kan niet opnieuw worden getoond; maak een nieuwe inschrijving aan als de setup niet is voltooid.</p>}
    {isExpired && !enrollmentSummary?.used_at ? <p className="error-banner" role="status"><strong>Token verlopen</strong><span>Maak een nieuw token aan om verder te gaan. Dit token wordt niet opnieuw getoond.</span></p> : null}
    <div className="generated-config"><h3>Niet-geheime nodeconfiguratie</h3><p>Sla deze configuratie op in het <code>.env</code>-bestand van de node-agent. Het bevat geen inschrijvingsgeheim.</p><pre aria-label="Niet-geheime nodeconfiguratie">{publicConfiguration}</pre></div>
    <div className="generated-config"><h3>Veilig startcommando</h3><p>Plak dit in een Bash-shell vanuit de node-agent-repository. Het controleert eerst het geselecteerde image, schakelt shell-tracing uit, leest het token zonder echo, maakt een tijdelijk env-bestand met mode 0600 en verwijdert dat bij succes, fout of signaal. Nadat Compose is gestart, controleert het of de container het vooraf gecontroleerde lokale image-ID gebruikt.</p><pre aria-label="Veilig startcommando">{startCommand}</pre></div>
    {localError ? <div className="error-banner" role="alert"><strong>Gereedheidscontrole vraagt aandacht</strong><span>{localError}</span></div> : null}
    <section className="enrollment-readiness" aria-labelledby="readiness-heading">
      <div className="panel-header"><div><span className="eyebrow">Verbinding · inventaris · gezondheid</span><h3 id="readiness-heading">Gereedheid van de node</h3></div><strong className={`readiness-verdict ${readiness.ready ? "ready" : "blocked"}`}>{readiness.ready ? "Node is klaar" : "Node is niet klaar"}</strong></div>
      <p>De gereedheid volgt het exacte node-ID dat aan deze inschrijving is gekoppeld. Een verbinding alleen betekent niet dat de node klaar is.</p>
      <ol className="readiness-checklist">{readiness.steps.map((step) => <li className={`readiness-step ${step.state}`} key={step.key}><div><strong>{step.label}</strong><span className="readiness-state">{STEP_STATE_LABELS[step.state]}</span></div><p>{step.detail}</p></li>)}</ol>
      {readiness.diagnostics.length ? <div className="readiness-diagnostics"><h4>Volgende stappen</h4><ul>{readiness.diagnostics.map((item) => <li key={item}>{item}</li>)}</ul></div> : null}
      {enrollmentSummary?.used_at && enrollmentSummary.enrolled_node_id ? <p className="role-note">Verwijder nadat de gereedheid is gehaald het eenmalige token met dit commando uit de containeromgeving van de node; de bewaarde identiteit en credential van de node blijven behouden:</p> : null}
      {enrollmentSummary?.used_at && enrollmentSummary.enrolled_node_id ? <pre aria-label="Inschrijvingsgeheim wissen uit nodecontainer">{cleanupCommand}</pre> : null}
      <div className="form-actions"><button type="button" onClick={() => void checkReadiness()} disabled={checking}>{checking ? "Controleren…" : "Gereedheid van node controleren"}</button>{!enrollmentSummary?.used_at && !revoked && !isExpired ? <button type="button" onClick={() => void revokeUnusedToken()} disabled={revoking}>{revoking ? "Intrekken…" : "Ongebruikt token intrekken"}</button> : null}<button type="button" onClick={onClose}>Wizard sluiten</button></div>
    </section>
  </section>;
}

function validateControlPlaneUrl(value: string): { ok: true; origin: string } | { ok: false; message: string } {
  try {
    const parsed = new URL(value.trim());
    const localHost = ["localhost", "127.0.0.1", "[::1]"].includes(parsed.hostname.toLowerCase());
    if ((parsed.protocol !== "https:" && !(parsed.protocol === "http:" && localHost)) || !parsed.hostname || parsed.username || parsed.password || parsed.pathname !== "/" || parsed.search || parsed.hash) {
      return { ok: false, message: "Voer een HTTPS-origin in zonder pad, query, fragment of ingebedde credentials. HTTP is alleen toegestaan voor localhost." };
    }
    return { ok: true, origin: parsed.origin };
  } catch {
    return { ok: false, message: "Voer een geldige ModelForge-server-URL in, zoals https://models.example.net." };
  }
}

function validateAgentImageReference(
  mode: "bundle" | "registry",
  releaseImageEntry: string,
  registryImageReference: string,
): { ok: true; value: AgentImageIdentity } | { ok: false; message: string } {
  if (mode === "registry") {
    const normalized = registryImageReference.trim();
    const digestPinnedReference = /^(?:[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]+)?)\/[a-z0-9]+(?:[._-][a-z0-9]+)*(?:\/[a-z0-9]+(?:[._-][a-z0-9]+)*)*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?@sha256:([a-f0-9]{64})$/;
    const match = normalized.match(digestPinnedReference);
    if (!match) {
      return { ok: false, message: "Voer een registry-imagereferentie in die is vastgepind met @sha256 en 64 kleine hex-tekens. Ontbrekende digests en zwevende tags worden geweigerd." };
    }
    return { ok: true, value: { mode: "registry", reference: normalized, digest: `sha256:${match[1]}` } };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(releaseImageEntry);
  } catch {
    return { ok: false, message: "Plak de Node Agent-imageregel uit het v1.3.0-rc.1-releasemanifest." };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, message: "De imageregel in het releasemanifest moet een JSON-object zijn." };
  }
  const outer = parsed as Record<string, unknown>;
  const images = outer.images && typeof outer.images === "object" && !Array.isArray(outer.images)
    ? outer.images as Record<string, unknown>
    : null;
  const recordValue = images?.["modelforge-node-agent"] ?? outer;
  if (!recordValue || typeof recordValue !== "object" || Array.isArray(recordValue)) {
    return { ok: false, message: "Het releasemanifest moet images.modelforge-node-agent bevatten." };
  }
  const record = recordValue as Record<string, unknown>;
  const tag = record.tag;
  const tagMatch = typeof tag === "string" ? tag.match(/^modelforge-node-agent:(\d+\.\d+\.\d+(?:-[0-9A-Za-z][0-9A-Za-z.-]*)?)$/) : null;
  if (!tagMatch || tagMatch[1] !== RC_IMAGE_VERSION || (typeof outer.version === "string" && outer.version !== RC_IMAGE_VERSION)) {
    return { ok: false, message: `Het releasemanifest moet de exacte ${RC_IMAGE_VERSION} Node Agent-tag bevatten; latest en andere versies worden geweigerd.` };
  }
  const labels = record.labels;
  const rootfsLayers = record.rootfs_layers;
  const architecture = record.architecture;
  if (!labels || typeof labels !== "object" || Array.isArray(labels) || !Array.isArray(rootfsLayers) || rootfsLayers.length === 0 || !rootfsLayers.every((layer) => typeof layer === "string" && /^sha256:[a-f0-9]{64}$/.test(layer)) || typeof architecture !== "string" || !/^[a-z0-9_]+$/.test(architecture)) {
    return { ok: false, message: "Het releasemanifest moet de architectuur, de RootFS-laagdigests en de OCI-labels van de Node Agent bevatten." };
  }
  const imageLabels = labels as Record<string, unknown>;
  const stableLabels: Record<string, string> = {};
  for (const [key, value] of Object.entries(imageLabels)) {
    if (!OCI_LABEL_KEY_PATTERN.test(key) || typeof value !== "string" || !value.trim() || /[\u0000-\u001f\u007f]/.test(value)) {
      return { ok: false, message: "Het releasemanifest van de Node Agent bevat een onverwacht of ongeldig OCI-label." };
    }
    stableLabels[key] = value;
  }
  for (const key of NODE_AGENT_RELEASE_LABEL_KEYS) {
    if (!stableLabels[key]) {
      return { ok: false, message: `Het releasemanifest van de Node Agent mist OCI-label ${key}.` };
    }
  }
  const revision = stableLabels["org.opencontainers.image.revision"];
  const version = stableLabels["org.opencontainers.image.version"];
  if (version !== RC_IMAGE_VERSION || typeof revision !== "string" || !/^[a-f0-9]{40}$/.test(revision)) {
    return { ok: false, message: "De manifestlabels van de Node Agent moeten overeenkomen met v1.3.0-rc.1 en de bronrevisie van 40 tekens bevatten." };
  }
  return {
    ok: true,
    value: { mode: "bundle", reference: tag as string, version, revision, architecture, labels: stableLabels, rootfsLayers: rootfsLayers as string[] },
  };
}

function parseLabels(source: string): Record<string, string | boolean> {
  const parsed: unknown = JSON.parse(source);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || Object.values(parsed).some((value) => typeof value !== "string" && typeof value !== "boolean")) {
    throw new Error("Labels moeten een JSON-object zijn met tekst- of booleanwaarden.");
  }
  return parsed as Record<string, string | boolean>;
}

function buildPublicConfiguration(origin: string, displayName: string, agentImage: AgentImageIdentity): string {
  const values = [
    `MODELFORGE_AGENT_CONTROL_PLANE_URL=${origin}`,
    `MODELFORGE_NODE_AGENT_IMAGE=${agentImage.reference}`,
    displayName.trim() ? `MODELFORGE_AGENT_DISPLAY_NAME=${JSON.stringify(displayName.trim())}` : null,
    "MODELFORGE_AGENT_IDENTITY_MODE=persisted",
    "MODELFORGE_AGENT_ACCELERATOR_MODE=nvidia",
    "MODELFORGE_AGENT_TLS_VERIFY=true",
  ];
  return values.filter((value): value is string => value !== null).join("\n");
}

function shellQuote(value: string): string {
  return `'${value.replaceAll("'", "'\\''")}'`;
}

function buildImageVerificationCommands(agentImage: AgentImageIdentity, pullRegistryDigest: boolean): string[] {
  const image = shellQuote(agentImage.reference);
  if (agentImage.mode === "registry") {
    const commands = pullRegistryDigest ? ["docker pull " + image] : [];
    commands.push(
      "repo_digests=$(docker image inspect --format " + shellQuote("{{range .RepoDigests}}{{println .}}{{end}}") + " " + image + ")",
      "printf '%s\\n' \"$repo_digests\" | grep -Fxq -- " + image + " || { printf '%s\\n' 'De lokale RepoDigest van het image komt niet overeen met de geselecteerde registry-digest.' >&2; exit 1; }",
      "expected_image_id=$(docker image inspect --format " + shellQuote("{{.Id}}") + " " + image + ")",
    );
    return commands;
  }
  return [
    "actual_rootfs_layers=$(docker image inspect --format " + shellQuote("{{json .RootFS.Layers}}") + " " + image + ") || { printf '%s\\n' 'Laad de bevroren RC-bundel met vier images voordat je de Node Agent start.' >&2; exit 1; }",
    "test \"$actual_rootfs_layers\" = " + shellQuote(JSON.stringify(agentImage.rootfsLayers)) + " || { printf '%s\\n' 'De RootFS-lagen van de geladen Node Agent komen niet overeen met het releasemanifest.' >&2; exit 1; }",
    "actual_architecture=$(docker image inspect --format " + shellQuote("{{.Architecture}}") + " " + image + ")",
    "test \"$actual_architecture\" = " + shellQuote(agentImage.architecture) + " || { printf '%s\\n' 'De architectuur van de geladen Node Agent komt niet overeen met het releasemanifest.' >&2; exit 1; }",
    ...buildReleaseLabelVerificationCommands(agentImage, image),
    "expected_image_id=$(docker image inspect --format " + shellQuote("{{.Id}}") + " " + image + ")",
  ];
}

function buildReleaseLabelVerificationCommands(
  agentImage: Extract<AgentImageIdentity, { mode: "bundle" }>,
  image: string,
): string[] {
  return Object.entries(agentImage.labels).flatMap(([key, value], index) => {
    const variable = `actual_release_label_${index}`;
    const format = shellQuote(`{{index .Config.Labels "${key}"}}`);
    return [
      `${variable}=$(docker image inspect --format ${format} ${image})`,
      `test "$${variable}" = ${shellQuote(value)} || { printf '%s\\n' 'Een OCI-label van de geladen Node Agent komt niet overeen met het releasemanifest.' >&2; exit 1; }`,
    ];
  });
}

function buildComposeImageProjectionGuard(agentImage: AgentImageIdentity): string[] {
  return [
    "compose_image=$(env -u MODELFORGE_NODE_AGENT_IMAGE docker compose --env-file .env -f docker-compose.node-agent.yml config --images)",
    "test \"$compose_image\" = " + shellQuote(agentImage.reference) + " || { printf '%s\\n' 'Compose is niet ingesteld om exact het geselecteerde Node Agent-image te starten.' >&2; exit 1; }",
  ];
}

function buildPostStartImageCheck(): string[] {
  return [
    "container_id=$(env -u MODELFORGE_NODE_AGENT_IMAGE docker compose --env-file .env -f docker-compose.node-agent.yml ps -q node-agent)",
    "test -n \"$container_id\" || { printf '%s\\n' 'Compose heeft de Node Agent-container niet aangemaakt.' >&2; exit 1; }",
    "container_image_id=$(docker inspect --format '{{.Image}}' \"$container_id\")",
    "test \"$container_image_id\" = \"$expected_image_id\" || { printf '%s\\n' 'Het image-ID van de draaiende Node Agent-container wijkt af van het geverifieerde lokale image.' >&2; exit 1; }",
  ];
}

function buildEnvAssignmentGuard(key: string, value: string): string[] {
  const countVariable = `${key}_ASSIGNMENT_COUNT`;
  const assignmentPattern = `^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=`;
  const expectedAssignment = shellQuote(`${key}=${value}`);
  return [
    `${countVariable}=$(grep -Ec ${shellQuote(assignmentPattern)} .env || true)`,
    `test "$${countVariable}" -eq 1 || { printf '%s\\n' '${key} moet precies één keer in .env zijn toegewezen.' >&2; exit 1; }`,
    `grep -Fqx -- ${expectedAssignment} .env || { printf '%s\\n' '${key} in .env komt niet overeen met de geselecteerde inschrijvingsconfiguratie.' >&2; exit 1; }`,
  ];
}

function buildStartCommand(origin: string, agentImage: AgentImageIdentity): string {
  return [
    "set +x",
    "set -eu",
    "set -o pipefail",
    "umask 077",
    "test -f .env || { printf '%s\\n' 'Sla eerst de niet-geheime nodeconfiguratie op in .env.' >&2; exit 1; }",
    ...buildEnvAssignmentGuard("MODELFORGE_AGENT_CONTROL_PLANE_URL", origin),
    ...buildEnvAssignmentGuard("MODELFORGE_NODE_AGENT_IMAGE", agentImage.reference),
    "if grep -Eq '^[[:space:]]*(export[[:space:]]+)?MODELFORGE_AGENT_ENROLLMENT_TOKEN[[:space:]]*=' .env; then printf '%s\\n' 'Verwijder het inschrijvingstoken uit .env voordat je start; bewaar het alleen in het tijdelijke promptbestand.' >&2; exit 1; fi",
    ...buildImageVerificationCommands(agentImage, true),
    ...buildComposeImageProjectionGuard(agentImage),
    "token_env_file=$(mktemp .env.enrollment.XXXXXX)",
    "cleanup_enrollment_secret() { rm -f \"$token_env_file\"; }",
    "trap cleanup_enrollment_secret EXIT",
    "trap 'exit 129' HUP",
    "trap 'exit 130' INT",
    "trap 'exit 143' TERM",
    "chmod 600 \"$token_env_file\"",
    "read -r -s -p 'Plak het eenmalige inschrijvingstoken: ' enrollment_token",
    "printf '\\n'",
    "printf 'MODELFORGE_AGENT_ENROLLMENT_TOKEN=%s\\n' \"$enrollment_token\" > \"$token_env_file\"",
    "unset enrollment_token",
    "env -u MODELFORGE_AGENT_ENROLLMENT_TOKEN -u MODELFORGE_AGENT_CONTROL_PLANE_URL -u MODELFORGE_NODE_AGENT_IMAGE docker compose --env-file .env --env-file \"$token_env_file\" -f docker-compose.node-agent.yml up -d --no-build --pull never node-agent",
    ...buildPostStartImageCheck(),
  ].join("\n");
}

function buildCleanupCommand(origin: string, agentImage: AgentImageIdentity): string {
  return [
    "set +x",
    "set -eu",
    "set -o pipefail",
    "test -f .env || { printf '%s\\n' 'Het .env-bestand met de niet-geheime nodeconfiguratie ontbreekt.' >&2; exit 1; }",
    ...buildEnvAssignmentGuard("MODELFORGE_AGENT_CONTROL_PLANE_URL", origin),
    ...buildEnvAssignmentGuard("MODELFORGE_NODE_AGENT_IMAGE", agentImage.reference),
    "if grep -Eq '^[[:space:]]*(export[[:space:]]+)?MODELFORGE_AGENT_ENROLLMENT_TOKEN[[:space:]]*=' .env; then printf '%s\\n' 'Verwijder het inschrijvingstoken uit .env voordat je de container opnieuw aanmaakt.' >&2; exit 1; fi",
    ...buildImageVerificationCommands(agentImage, false),
    ...buildComposeImageProjectionGuard(agentImage),
    "env -u MODELFORGE_AGENT_ENROLLMENT_TOKEN -u MODELFORGE_AGENT_CONTROL_PLANE_URL -u MODELFORGE_NODE_AGENT_IMAGE docker compose --env-file .env -f docker-compose.node-agent.yml up -d --no-build --pull never --force-recreate node-agent",
    ...buildPostStartImageCheck(),
  ].join("\n");
}

function evaluateReadiness(
  summary: EnrollmentSummary | null,
  hardware: HardwareState | null,
  supportedProtocols: number[],
  now: number,
): { ready: boolean; steps: ReadinessStep[]; diagnostics: string[] } {
  const steps: ReadinessStep[] = [];
  const diagnostics: string[] = [];
  if (!summary) {
    steps.push({ key: "enrollment", label: "Inschrijving", state: "unknown", detail: "Controleer het inschrijvingsrecord om te zien of de agent dit token heeft gebruikt." });
    for (const [key, label] of [["connection", "Verbinding"], ["inventory", "Inventaris"], ["protocol", "Protocol"], ["health", "Agentgezondheid"], ["telemetry", "Telemetrie"]]) {
      steps.push({ key, label, state: "unknown", detail: "Onbekend — er is nog geen node-ID van de inschrijving teruggegeven." });
    }
    return { ready: false, steps, diagnostics: ["Controleer de status van deze inschrijving. Verbinding en inventaris kunnen pas veilig worden toegewezen als de API de inschrijving aan een node-ID koppelt."] };
  }
  if (summary.revoked_at) {
    steps.push({ key: "enrollment", label: "Inschrijving", state: "blocked", detail: "Dit token is ingetrokken. Maak een nieuwe inschrijving aan om verder te gaan." });
    diagnostics.push("Een ingetrokken inschrijving kan niet opnieuw worden gebruikt; geef een nieuw eenmalig token uit.");
  } else if (!summary.used_at && Date.parse(summary.expires_at) <= now) {
    steps.push({ key: "enrollment", label: "Inschrijving", state: "blocked", detail: "Dit token is verlopen voordat de agent het gebruikte." });
    diagnostics.push("Geef een nieuw token uit en configureer de node vóór de vervaldatum.");
  } else if (!summary.used_at) {
    steps.push({ key: "enrollment", label: "Inschrijving", state: "waiting", detail: `Wachten tot de agent dit token gebruikt; het verloopt ${formatDateTime(summary.expires_at)}.` });
    diagnostics.push("Start de uitgaande Node Agent op de doelhost. Controleer DNS, uitgaand HTTPS, CA-vertrouwen en de opstartlogs als de agent zich niet inschrijft.");
  } else if (!summary.enrolled_node_id) {
    steps.push({ key: "enrollment", label: "Inschrijving", state: "blocked", detail: "Het token is gebruikt, maar de API heeft het bijbehorende node-ID niet teruggegeven." });
    diagnostics.push("Vernieuw het inschrijvingsrecord. Leid een node niet af uit de weergavenaam of hostnaam.");
  } else {
    steps.push({ key: "enrollment", label: "Inschrijving", state: "ready", detail: `Token gebruikt op ${formatDateTime(summary.used_at)} en gekoppeld aan node ${summary.enrolled_node_id}.` });
  }

  if (!summary.enrolled_node_id) {
    for (const [key, label] of [["connection", "Verbinding"], ["inventory", "Inventaris"], ["protocol", "Protocol"], ["health", "Agentgezondheid"], ["telemetry", "Telemetrie"]]) {
      steps.push({ key, label, state: "unknown", detail: "Onbekend — er is nog geen node-ID van de inschrijving teruggegeven." });
    }
    if (summary.used_at && !summary.revoked_at) diagnostics.push("Het inschrijvingsrecord heeft geen gekoppeld node-ID. Dit is een onvolledig API-resultaat; markeer de node niet als klaar.");
    return { ready: false, steps, diagnostics };
  }

  const node = hardware?.nodes.find((item) => item.id === summary.enrolled_node_id) ?? null;
  if (!node) {
    steps.push({ key: "connection", label: "Verbinding", state: "waiting", detail: `Node ${summary.enrolled_node_id} staat nog niet in de hardware-inventaris.` });
    for (const [key, label] of [["inventory", "Inventaris"], ["protocol", "Protocol"], ["health", "Agentgezondheid"], ["telemetry", "Telemetrie"]]) {
      steps.push({ key, label, state: "waiting", detail: `Wachten op hardwaregegevens van node ${summary.enrolled_node_id}.` });
    }
    diagnostics.push("Controleer de uitgaande ModelForge-server-URL van de agent, het TLS/CA-vertrouwen en de gesaneerde laatste verbindingsfout. Het inschrijvingstoken is eenmalig; probeer het niet opnieuw.");
    return { ready: false, steps, diagnostics };
  }

  const heartbeatAge = ageSeconds(node.last_heartbeat_at, now);
  if (node.liveness === "online") {
    steps.push({ key: "connection", label: "Verbinding", state: "ready", detail: `Heartbeat is online; laatste heartbeat ${formatAge(heartbeatAge)}.` });
  } else {
    steps.push({ key: "connection", label: "Verbinding", state: "blocked", detail: `Liveness is ${node.liveness}; heartbeat-leeftijd ${formatAge(heartbeatAge)}.${node.last_connection_error ? ` Laatste gesaneerde verbindingsfout: ${node.last_connection_error}` : ""}` });
    diagnostics.push("Controleer de ModelForge-server-URL en het uitgaande HTTPS-verkeer vanaf de node. Bekijk de gesaneerde status van de agentcontainer en controleer daarna of het persistente statusvolume van de node is gekoppeld.");
  }

  const inventoryAge = node.inventory_age_seconds ?? ageSeconds(node.last_inventory_received_at, now);
  if (!node.last_inventory_received_at || inventoryAge === null) {
    steps.push({ key: "inventory", label: "Inventaris", state: "waiting", detail: "Er is nog geen inventarisrapport van de node ontvangen." });
    diagnostics.push("Controleer de NVIDIA-preflight en de publicatiestatus van de agentinventaris. Een node met alleen CPU moet accelerator-modus `cpu` of `auto` gebruiken.");
  } else if (inventoryAge > INVENTORY_MAX_AGE_SECONDS) {
    steps.push({ key: "inventory", label: "Inventaris", state: "blocked", detail: `Inventaris is verouderd: leeftijd ${formatAge(inventoryAge)}; de wizard vereist een rapport binnen 10 minuten.` });
    diagnostics.push("Controleer het ingestelde inventarisinterval, de publicatiefouten van de agent en of zijn identiteit naar deze ModelForge-server publiceert.");
  } else {
    steps.push({ key: "inventory", label: "Inventaris", state: "ready", detail: `Inventaris ${formatAge(inventoryAge)} geleden ontvangen: ${node.accelerators.length} accelerator(s), ${node.storage.length} opslagroot(s).` });
  }

  if (node.protocol_version === null || node.protocol_version === undefined) {
    steps.push({ key: "protocol", label: "Protocol", state: "waiting", detail: "De agent heeft geen protocolversie gemeld." });
    diagnostics.push("Controleer de agentversie en de heartbeat-publicatie. De ModelForge-server kan de compatibiliteit niet bevestigen zonder protocolversie.");
  } else if (!supportedProtocols.length) {
    steps.push({ key: "protocol", label: "Protocol", state: "unknown", detail: `Agent meldt protocol ${node.protocol_version}; de ondersteunde versies van de ModelForge-server zijn niet geladen.` });
    diagnostics.push("Vernieuw de versie-informatie van de ModelForge-server in de Console en controleer de gereedheid daarna opnieuw.");
  } else if (!supportedProtocols.includes(node.protocol_version)) {
    steps.push({ key: "protocol", label: "Protocol", state: "blocked", detail: `Agentprotocol ${node.protocol_version} wordt niet ondersteund; de ModelForge-server ondersteunt ${supportedProtocols.join(", ")}.` });
    diagnostics.push("Installeer een Node Agent-release die een van de genoemde protocolversies ondersteunt en controleer de gereedheid daarna opnieuw.");
  } else {
    steps.push({ key: "protocol", label: "Protocol", state: "ready", detail: `Agentprotocol ${node.protocol_version} wordt ondersteund door deze ModelForge-server.` });
  }

  if (!node.enabled) {
    steps.push({ key: "health", label: "Agentgezondheid", state: "blocked", detail: "De node is uitgeschakeld; de ModelForge-server plant er geen werk op in." });
    diagnostics.push("Schakel de node pas in nadat je inventaris, protocolcompatibiliteit en credentialstatus hebt bevestigd.");
  } else if (node.agent_health === "healthy") {
    steps.push({ key: "health", label: "Agentgezondheid", state: "ready", detail: "De node is ingeschakeld en de agentcredential en het protocol worden geaccepteerd." });
  } else {
    const state: StepState = node.agent_health === "unknown" ? "waiting" : "blocked";
    const detail = node.agent_health === "incompatible"
      ? `Agentgezondheid is incompatibel (protocol ${node.protocol_version ?? "onbekend"}).`
      : node.agent_health === "revoked"
        ? "Agentgezondheid is ingetrokken; de nodecredential wordt niet meer geaccepteerd."
        : "De ModelForge-server heeft de agentgezondheid nog niet bevestigd.";
    steps.push({ key: "health", label: "Agentgezondheid", state, detail });
    diagnostics.push(node.agent_health === "revoked"
      ? "Gebruik de ondersteunde herstelprocedure voor nodecredentials met een nieuwe eenmalige inschrijving; de oude credential blijft ingetrokken."
      : "Controleer of de node is ingeschakeld en of zijn credential actueel is. Bij protocolincompatibiliteit is een compatibele Node Agent-release nodig.");
  }

  const telemetryAge = node.telemetry_age_seconds ?? ageSeconds(node.last_telemetry_received_at, now);
  if (!node.last_telemetry_received_at || telemetryAge === null) {
    steps.push({ key: "telemetry", label: "Telemetrie", state: "waiting", detail: "Er is nog geen telemetrierapport ontvangen." });
    diagnostics.push("Controleer de telemetriepublicatiestatus van de agent en de laatste verbindingsfout van de agent.");
  } else if (telemetryAge > TELEMETRY_MAX_AGE_SECONDS) {
    steps.push({ key: "telemetry", label: "Telemetrie", state: "blocked", detail: `Telemetrie is verouderd: telemetrieleeftijd ${formatAge(telemetryAge)} (standaard actualiteitslimiet 90 seconden).` });
    diagnostics.push("Controleer de ingestelde actualiteitslimiet voor telemetrie, de telemetrieverzameling en de publicatiefouten van de agent.");
  } else {
    steps.push({ key: "telemetry", label: "Telemetrie", state: "ready", detail: `Telemetrieleeftijd: ${formatAge(telemetryAge)}.` });
  }

  return { ready: steps.every((step) => step.state === "ready"), steps, diagnostics: [...new Set(diagnostics)] };
}

function ageSeconds(value: string | null | undefined, now: number): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? Math.max(0, Math.floor((now - parsed) / 1000)) : null;
}

function formatAge(seconds: number | null): string {
  if (seconds === null) return "onbekend";
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  return `${Math.floor(seconds / 3600)}u ${Math.floor((seconds % 3600) / 60)}m`;
}
