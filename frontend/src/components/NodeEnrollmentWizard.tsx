import { useEffect, useState, type FormEvent } from "react";

import { api, controlPlaneOriginForAgent, operatorCredentialReference } from "../lib/api";
import type { EnrollmentCreated, EnrollmentSummary, EnrollmentRequest, HardwareState, NodeState } from "../types";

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
  { value: 300, label: "5 minutes" },
  { value: 900, label: "15 minutes" },
  { value: 3600, label: "1 hour" },
  { value: 86400, label: "24 hours" },
] as const;

type StepState = "unknown" | "waiting" | "ready" | "blocked";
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
      const message = cause instanceof Error ? cause.message : "Node enrollment could not be created.";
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
      const message = cause instanceof Error ? cause.message : "Node readiness could not be checked.";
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
      const message = cause instanceof Error ? cause.message : "Enrollment token could not be revoked.";
      setLocalError(message);
      onError(message);
    } finally {
      setRevoking(false);
    }
  }

  if (!created) {
    return <form className="panel enrollment-panel" onSubmit={(event) => void submit(event)}>
      <span className="eyebrow">SECURE NODE ENROLLMENT</span>
      <div className="panel-header"><div><h2>Enroll a compute node</h2><p>Create one short-lived token for one node identity.</p></div><button type="button" className="icon-action" aria-label="Close enrollment wizard" onClick={onClose}>×</button></div>
      {!sessionCredential ? <label>Admin API key<input type="password" required value={adminToken} onChange={(event) => setAdminToken(event.target.value)} autoComplete="off" /></label> : <p className="role-note">Enrollment is authorized with your verified admin session.</p>}
      <label>Display name<input value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="RC canary node" autoComplete="off" /></label>
      <label>Node role<input value={role} onChange={(event) => setRole(event.target.value)} placeholder="worker" autoComplete="off" /></label>
      <label>Labels (JSON)<input value={labelsJson} onChange={(event) => setLabelsJson(event.target.value)} spellCheck={false} /></label>
      <fieldset className="agent-image-source">
        <legend>Node Agent image source</legend>
        <label><input type="radio" name="agent-image-source" value="bundle" checked={agentImageMode === "bundle"} onChange={() => setAgentImageMode("bundle")} />Local v1.3.0-rc.1 release bundle</label>
        <label><input type="radio" name="agent-image-source" value="registry" checked={agentImageMode === "registry"} onChange={() => setAgentImageMode("registry")} />Registry image pinned by digest</label>
      </fieldset>
      {agentImageMode === "bundle" ? <>
        <label>Node Agent image entry from the release manifest<textarea value={releaseImageEntry} onChange={(event) => setReleaseImageEntry(event.target.value)} rows={7} spellCheck={false} placeholder='Paste images.modelforge-node-agent from modelforge-1.3.0-rc.1-release-manifest.json' aria-invalid={!validatedAgentImage.ok} /></label>
        <p className="role-note">Verify SHA256SUMS and load the four-image tar first. Paste the matching manifest entry; the wizard checks its tag, architecture, exact RootFS layers, and every OCI label. It ignores the build-host image ID because Docker can rewrite it during load.</p>
      </> : <>
        <label>Exact Node Agent registry image digest<input value={registryImageReference} onChange={(event) => setRegistryImageReference(event.target.value)} placeholder="registry.example.net/team/modelforge-node-agent@sha256:<64 hex characters>" autoComplete="off" aria-invalid={!validatedAgentImage.ok} /></label>
        <p className="role-note">The generated command pulls this immutable digest, verifies the local RepoDigest, and prevents Compose from pulling another image.</p>
      </>}
      {!validatedAgentImage.ok ? <p className="field-error" role="alert">{validatedAgentImage.message}</p> : null}
      <label>Control plane URL<input value={controlPlaneUrl} readOnly aria-invalid={!validatedControlPlaneUrl.ok} /></label>
      {!validatedControlPlaneUrl.ok ? <p className="field-error" role="alert">{validatedControlPlaneUrl.message}</p> : <p className="role-note">This is locked to the Console's current API origin. The node must reach this HTTPS origin; HTTP is accepted only for localhost development.</p>}
      <label>Enrollment token expires in<select value={expiresInSeconds} onChange={(event) => setExpiresInSeconds(Number(event.target.value))}>{EXPIRY_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>
      <div className="eligibility-options"><label><input type="checkbox" checked={labEligible} onChange={(event) => setLabEligible(event.target.checked)} />Lab eligible</label><label><input type="checkbox" checked={benchmarkEligible} onChange={(event) => setBenchmarkEligible(event.target.checked)} />Benchmark eligible</label></div>
      <p className="role-note">Production eligibility is locked off for RC enrollment. A canary must pass separate acceptance before an administrator can change eligibility.</p>
      {localError ? <div className="error-banner" role="alert"><strong>Enrollment was not created</strong><span>{localError}</span></div> : null}
      <div className="form-actions"><button type="button" onClick={onClose}>Cancel</button><button type="submit" disabled={submitting || !adminToken || !validatedControlPlaneUrl.ok || !validatedAgentImage.ok}>{submitting ? "Creating…" : "Create enrollment token"}</button></div>
    </form>;
  }

  return <section className="panel enrollment-panel" aria-labelledby="enrollment-result-title">
    <span className="eyebrow">ONE-TIME ENROLLMENT</span>
    <div className="panel-header"><div><h2 id="enrollment-result-title">Configure the node agent</h2><p>Enrollment ID <code>{created.id}</code></p></div><button type="button" className="icon-action" aria-label="Close enrollment wizard" onClick={onClose}>×</button></div>
    <p>The token is shown once and remains in component memory only. It expires {new Date(created.expires_at).toLocaleString()} and is consumed by the first successful enrollment.</p>
    {oneTimeToken && !isExpired ? <label>One-time enrollment token<code className="secret-output" aria-label="One-time enrollment token">{oneTimeToken}</code></label> : <p className="role-note">The one-time token has been cleared. It cannot be revealed again; create a fresh enrollment if setup did not complete.</p>}
    {isExpired && !enrollmentSummary?.used_at ? <p className="error-banner" role="status"><strong>Token expired</strong><span>Issue a new token to continue. This token will not be shown again.</span></p> : null}
    <div className="generated-config"><h3>Non-secret node configuration</h3><p>Save this configuration to the node agent's <code>.env</code> file. It contains no enrollment secret.</p><pre aria-label="Non-secret node configuration">{publicConfiguration}</pre></div>
    <div className="generated-config"><h3>Safe start command</h3><p>Paste into a Bash shell from the node agent repository. It checks the selected image before prompting, disables shell tracing, reads the token without echo, creates a temporary mode-0600 env file, and removes it on success, error, or signal. After Compose starts, it verifies the container uses the prechecked local image ID.</p><pre aria-label="Safe start command">{startCommand}</pre></div>
    {localError ? <div className="error-banner" role="alert"><strong>Readiness check needs attention</strong><span>{localError}</span></div> : null}
    <section className="enrollment-readiness" aria-labelledby="readiness-heading">
      <div className="panel-header"><div><span className="eyebrow">CONNECTION · INVENTORY · HEALTH</span><h3 id="readiness-heading">Node readiness</h3></div><strong className={`readiness-verdict ${readiness.ready ? "ready" : "blocked"}`}>{readiness.ready ? "Node is ready" : "Node is not ready"}</strong></div>
      <p>Readiness follows the exact node ID linked to this enrollment. A connection alone does not mean the node is ready.</p>
      <ol className="readiness-checklist">{readiness.steps.map((step) => <li className={`readiness-step ${step.state}`} key={step.key}><div><strong>{step.label}</strong><span className="readiness-state">{step.state.toUpperCase()}</span></div><p>{step.detail}</p></li>)}</ol>
      {readiness.diagnostics.length ? <div className="readiness-diagnostics"><h4>Next steps</h4><ul>{readiness.diagnostics.map((item) => <li key={item}>{item}</li>)}</ul></div> : null}
      {enrollmentSummary?.used_at && enrollmentSummary.enrolled_node_id ? <p className="role-note">After readiness passes, remove the one-time token from the node container environment with this command; it preserves the node's persisted identity and credential:</p> : null}
      {enrollmentSummary?.used_at && enrollmentSummary.enrolled_node_id ? <pre aria-label="Clear enrollment secret from node container">{cleanupCommand}</pre> : null}
      <div className="form-actions"><button type="button" onClick={() => void checkReadiness()} disabled={checking}>{checking ? "Checking…" : "Check node readiness"}</button>{!enrollmentSummary?.used_at && !revoked && !isExpired ? <button type="button" onClick={() => void revokeUnusedToken()} disabled={revoking}>{revoking ? "Revoking…" : "Revoke unused token"}</button> : null}<button type="button" onClick={onClose}>Close wizard</button></div>
    </section>
  </section>;
}

function validateControlPlaneUrl(value: string): { ok: true; origin: string } | { ok: false; message: string } {
  try {
    const parsed = new URL(value.trim());
    const localHost = ["localhost", "127.0.0.1", "[::1]"].includes(parsed.hostname.toLowerCase());
    if ((parsed.protocol !== "https:" && !(parsed.protocol === "http:" && localHost)) || !parsed.hostname || parsed.username || parsed.password || parsed.pathname !== "/" || parsed.search || parsed.hash) {
      return { ok: false, message: "Enter an HTTPS origin with no path, query, fragment, or embedded credentials. HTTP is allowed only for localhost." };
    }
    return { ok: true, origin: parsed.origin };
  } catch {
    return { ok: false, message: "Enter a valid control plane URL, such as https://models.example.net." };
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
      return { ok: false, message: "Enter a registry image reference pinned with @sha256 and 64 lowercase hex characters. Missing digests and floating tags are rejected." };
    }
    return { ok: true, value: { mode: "registry", reference: normalized, digest: `sha256:${match[1]}` } };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(releaseImageEntry);
  } catch {
    return { ok: false, message: "Paste the Node Agent image entry from the v1.3.0-rc.1 release manifest." };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, message: "The release manifest image entry must be a JSON object." };
  }
  const outer = parsed as Record<string, unknown>;
  const images = outer.images && typeof outer.images === "object" && !Array.isArray(outer.images)
    ? outer.images as Record<string, unknown>
    : null;
  const recordValue = images?.["modelforge-node-agent"] ?? outer;
  if (!recordValue || typeof recordValue !== "object" || Array.isArray(recordValue)) {
    return { ok: false, message: "The release manifest must contain images.modelforge-node-agent." };
  }
  const record = recordValue as Record<string, unknown>;
  const tag = record.tag;
  const tagMatch = typeof tag === "string" ? tag.match(/^modelforge-node-agent:(\d+\.\d+\.\d+(?:-[0-9A-Za-z][0-9A-Za-z.-]*)?)$/) : null;
  if (!tagMatch || tagMatch[1] !== RC_IMAGE_VERSION || (typeof outer.version === "string" && outer.version !== RC_IMAGE_VERSION)) {
    return { ok: false, message: `The release manifest must identify the exact ${RC_IMAGE_VERSION} Node Agent tag; latest and other versions are rejected.` };
  }
  const labels = record.labels;
  const rootfsLayers = record.rootfs_layers;
  const architecture = record.architecture;
  if (!labels || typeof labels !== "object" || Array.isArray(labels) || !Array.isArray(rootfsLayers) || rootfsLayers.length === 0 || !rootfsLayers.every((layer) => typeof layer === "string" && /^sha256:[a-f0-9]{64}$/.test(layer)) || typeof architecture !== "string" || !/^[a-z0-9_]+$/.test(architecture)) {
    return { ok: false, message: "The release manifest must include the Node Agent architecture, RootFS layer digests, and OCI labels." };
  }
  const imageLabels = labels as Record<string, unknown>;
  const stableLabels: Record<string, string> = {};
  for (const [key, value] of Object.entries(imageLabels)) {
    if (!OCI_LABEL_KEY_PATTERN.test(key) || typeof value !== "string" || !value.trim() || /[\u0000-\u001f\u007f]/.test(value)) {
      return { ok: false, message: "The Node Agent release manifest contains an unexpected or invalid OCI label." };
    }
    stableLabels[key] = value;
  }
  for (const key of NODE_AGENT_RELEASE_LABEL_KEYS) {
    if (!stableLabels[key]) {
      return { ok: false, message: `The Node Agent release manifest is missing OCI label ${key}.` };
    }
  }
  const revision = stableLabels["org.opencontainers.image.revision"];
  const version = stableLabels["org.opencontainers.image.version"];
  if (version !== RC_IMAGE_VERSION || typeof revision !== "string" || !/^[a-f0-9]{40}$/.test(revision)) {
    return { ok: false, message: "The Node Agent manifest labels must match v1.3.0-rc.1 and include its 40-character source revision." };
  }
  return {
    ok: true,
    value: { mode: "bundle", reference: tag as string, version, revision, architecture, labels: stableLabels, rootfsLayers: rootfsLayers as string[] },
  };
}

function parseLabels(source: string): Record<string, string | boolean> {
  const parsed: unknown = JSON.parse(source);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || Object.values(parsed).some((value) => typeof value !== "string" && typeof value !== "boolean")) {
    throw new Error("Labels must be a JSON object with string or boolean values.");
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
      "printf '%s\\n' \"$repo_digests\" | grep -Fxq -- " + image + " || { printf '%s\\n' 'The local image RepoDigest does not match the selected registry digest.' >&2; exit 1; }",
      "expected_image_id=$(docker image inspect --format " + shellQuote("{{.Id}}") + " " + image + ")",
    );
    return commands;
  }
  return [
    "actual_rootfs_layers=$(docker image inspect --format " + shellQuote("{{json .RootFS.Layers}}") + " " + image + ") || { printf '%s\\n' 'Load the frozen four-image RC bundle before starting the Node Agent.' >&2; exit 1; }",
    "test \"$actual_rootfs_layers\" = " + shellQuote(JSON.stringify(agentImage.rootfsLayers)) + " || { printf '%s\\n' 'The loaded Node Agent RootFS layers do not match the release manifest.' >&2; exit 1; }",
    "actual_architecture=$(docker image inspect --format " + shellQuote("{{.Architecture}}") + " " + image + ")",
    "test \"$actual_architecture\" = " + shellQuote(agentImage.architecture) + " || { printf '%s\\n' 'The loaded Node Agent architecture does not match the release manifest.' >&2; exit 1; }",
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
      `test "$${variable}" = ${shellQuote(value)} || { printf '%s\\n' 'A loaded Node Agent OCI label does not match the release manifest.' >&2; exit 1; }`,
    ];
  });
}

function buildComposeImageProjectionGuard(agentImage: AgentImageIdentity): string[] {
  return [
    "compose_image=$(env -u MODELFORGE_NODE_AGENT_IMAGE docker compose --env-file .env -f docker-compose.node-agent.yml config --images)",
    "test \"$compose_image\" = " + shellQuote(agentImage.reference) + " || { printf '%s\\n' 'Compose is not configured to start the exact selected Node Agent image.' >&2; exit 1; }",
  ];
}

function buildPostStartImageCheck(): string[] {
  return [
    "container_id=$(env -u MODELFORGE_NODE_AGENT_IMAGE docker compose --env-file .env -f docker-compose.node-agent.yml ps -q node-agent)",
    "test -n \"$container_id\" || { printf '%s\\n' 'Compose did not create the Node Agent container.' >&2; exit 1; }",
    "container_image_id=$(docker inspect --format '{{.Image}}' \"$container_id\")",
    "test \"$container_image_id\" = \"$expected_image_id\" || { printf '%s\\n' 'The running Node Agent container image ID differs from the verified local image.' >&2; exit 1; }",
  ];
}

function buildEnvAssignmentGuard(key: string, value: string): string[] {
  const countVariable = `${key}_ASSIGNMENT_COUNT`;
  const assignmentPattern = `^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=`;
  const expectedAssignment = shellQuote(`${key}=${value}`);
  return [
    `${countVariable}=$(grep -Ec ${shellQuote(assignmentPattern)} .env || true)`,
    `test "$${countVariable}" -eq 1 || { printf '%s\\n' '${key} must be assigned exactly once in .env.' >&2; exit 1; }`,
    `grep -Fqx -- ${expectedAssignment} .env || { printf '%s\\n' '${key} in .env does not match the selected enrollment configuration.' >&2; exit 1; }`,
  ];
}

function buildStartCommand(origin: string, agentImage: AgentImageIdentity): string {
  return [
    "set +x",
    "set -eu",
    "set -o pipefail",
    "umask 077",
    "test -f .env || { printf '%s\\n' 'Save the non-secret node configuration to .env first.' >&2; exit 1; }",
    ...buildEnvAssignmentGuard("MODELFORGE_AGENT_CONTROL_PLANE_URL", origin),
    ...buildEnvAssignmentGuard("MODELFORGE_NODE_AGENT_IMAGE", agentImage.reference),
    "if grep -Eq '^[[:space:]]*(export[[:space:]]+)?MODELFORGE_AGENT_ENROLLMENT_TOKEN[[:space:]]*=' .env; then printf '%s\\n' 'Remove the enrollment token from .env before starting; keep it only in the temporary prompt file.' >&2; exit 1; fi",
    ...buildImageVerificationCommands(agentImage, true),
    ...buildComposeImageProjectionGuard(agentImage),
    "token_env_file=$(mktemp .env.enrollment.XXXXXX)",
    "cleanup_enrollment_secret() { rm -f \"$token_env_file\"; }",
    "trap cleanup_enrollment_secret EXIT",
    "trap 'exit 129' HUP",
    "trap 'exit 130' INT",
    "trap 'exit 143' TERM",
    "chmod 600 \"$token_env_file\"",
    "read -r -s -p 'Paste the one-time enrollment token: ' enrollment_token",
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
    "test -f .env || { printf '%s\\n' 'The non-secret node configuration .env file is missing.' >&2; exit 1; }",
    ...buildEnvAssignmentGuard("MODELFORGE_AGENT_CONTROL_PLANE_URL", origin),
    ...buildEnvAssignmentGuard("MODELFORGE_NODE_AGENT_IMAGE", agentImage.reference),
    "if grep -Eq '^[[:space:]]*(export[[:space:]]+)?MODELFORGE_AGENT_ENROLLMENT_TOKEN[[:space:]]*=' .env; then printf '%s\\n' 'Remove the enrollment token from .env before recreating the container.' >&2; exit 1; fi",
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
    steps.push({ key: "enrollment", label: "Enrollment", state: "unknown", detail: "Check the enrollment record to learn whether the agent used this token." });
    for (const [key, label] of [["connection", "Connection"], ["inventory", "Inventory"], ["protocol", "Protocol"], ["health", "Agent health"], ["telemetry", "Telemetry"]]) {
      steps.push({ key, label, state: "unknown", detail: "UNKNOWN — no enrolled node ID has been returned yet." });
    }
    return { ready: false, steps, diagnostics: ["Check this enrollment's status. Connection and inventory cannot be attributed safely until the API links it to a node ID."] };
  }
  if (summary.revoked_at) {
    steps.push({ key: "enrollment", label: "Enrollment", state: "blocked", detail: "This token was revoked. Create a fresh enrollment to continue." });
    diagnostics.push("A revoked enrollment cannot be reused; issue a new one-time token.");
  } else if (!summary.used_at && Date.parse(summary.expires_at) <= now) {
    steps.push({ key: "enrollment", label: "Enrollment", state: "blocked", detail: "This token expired before the agent used it." });
    diagnostics.push("Issue a fresh token and configure the node before its expiry.");
  } else if (!summary.used_at) {
    steps.push({ key: "enrollment", label: "Enrollment", state: "waiting", detail: `Waiting for the agent to use this token; it expires ${new Date(summary.expires_at).toLocaleString()}.` });
    diagnostics.push("Start the outbound Node Agent on the target host. Check its DNS, outbound HTTPS, CA trust, and startup logs if it does not enroll.");
  } else if (!summary.enrolled_node_id) {
    steps.push({ key: "enrollment", label: "Enrollment", state: "blocked", detail: "The token was used, but the API did not return its enrolled node ID." });
    diagnostics.push("Refresh the enrollment record. Do not infer a node by display name or hostname.");
  } else {
    steps.push({ key: "enrollment", label: "Enrollment", state: "ready", detail: `Token used at ${new Date(summary.used_at).toLocaleString()} and linked to node ${summary.enrolled_node_id}.` });
  }

  if (!summary.enrolled_node_id) {
    for (const [key, label] of [["connection", "Connection"], ["inventory", "Inventory"], ["protocol", "Protocol"], ["health", "Agent health"], ["telemetry", "Telemetry"]]) {
      steps.push({ key, label, state: "unknown", detail: "UNKNOWN — no enrolled node ID has been returned yet." });
    }
    if (summary.used_at && !summary.revoked_at) diagnostics.push("The enrollment record has no linked node ID. This is an incomplete API result; do not mark the node ready.");
    return { ready: false, steps, diagnostics };
  }

  const node = hardware?.nodes.find((item) => item.id === summary.enrolled_node_id) ?? null;
  if (!node) {
    steps.push({ key: "connection", label: "Connection", state: "waiting", detail: `Node ${summary.enrolled_node_id} is not in the hardware inventory yet.` });
    for (const [key, label] of [["inventory", "Inventory"], ["protocol", "Protocol"], ["health", "Agent health"], ["telemetry", "Telemetry"]]) {
      steps.push({ key, label, state: "waiting", detail: `Waiting for hardware data for node ${summary.enrolled_node_id}.` });
    }
    diagnostics.push("Check the agent's outbound control-plane URL, TLS/CA trust, and sanitized last connection error. The enrollment token is single-use; do not retry it.");
    return { ready: false, steps, diagnostics };
  }

  const heartbeatAge = ageSeconds(node.last_heartbeat_at, now);
  if (node.liveness === "online") {
    steps.push({ key: "connection", label: "Connection", state: "ready", detail: `Heartbeat is online; last heartbeat ${formatAge(heartbeatAge)}.` });
  } else {
    steps.push({ key: "connection", label: "Connection", state: "blocked", detail: `Liveness is ${node.liveness}; heartbeat age ${formatAge(heartbeatAge)}.${node.last_connection_error ? ` Last sanitized connection error: ${node.last_connection_error}` : ""}` });
    diagnostics.push("Check the control-plane URL and outbound HTTPS from the node. Review the agent container's sanitized status, then confirm the node's persisted state volume is mounted.");
  }

  const inventoryAge = node.inventory_age_seconds ?? ageSeconds(node.last_inventory_received_at, now);
  if (!node.last_inventory_received_at || inventoryAge === null) {
    steps.push({ key: "inventory", label: "Inventory", state: "waiting", detail: "No node inventory report has been received yet." });
    diagnostics.push("Check NVIDIA preflight and the agent's inventory publication status. A CPU-only node must use accelerator mode `cpu` or `auto`.");
  } else if (inventoryAge > INVENTORY_MAX_AGE_SECONDS) {
    steps.push({ key: "inventory", label: "Inventory", state: "blocked", detail: `Inventory is stale: age ${formatAge(inventoryAge)}; the wizard requires a report within 10 minutes.` });
    diagnostics.push("Check the configured inventory interval, the agent's publication errors, and whether its identity is publishing to this control plane.");
  } else {
    steps.push({ key: "inventory", label: "Inventory", state: "ready", detail: `Inventory received ${formatAge(inventoryAge)} ago: ${node.accelerators.length} accelerator(s), ${node.storage.length} storage root(s).` });
  }

  if (node.protocol_version === null || node.protocol_version === undefined) {
    steps.push({ key: "protocol", label: "Protocol", state: "waiting", detail: "The agent has not reported a protocol version." });
    diagnostics.push("Check the agent version and its heartbeat publication. The control plane cannot confirm compatibility without a protocol version.");
  } else if (!supportedProtocols.length) {
    steps.push({ key: "protocol", label: "Protocol", state: "unknown", detail: `Agent reports protocol ${node.protocol_version}; supported control-plane versions are not loaded.` });
    diagnostics.push("Refresh the Console's control-plane version information, then check readiness again.");
  } else if (!supportedProtocols.includes(node.protocol_version)) {
    steps.push({ key: "protocol", label: "Protocol", state: "blocked", detail: `Agent protocol ${node.protocol_version} is unsupported; the control plane supports ${supportedProtocols.join(", ")}.` });
    diagnostics.push("Install a Node Agent release that supports one of the listed protocol versions, then check readiness again.");
  } else {
    steps.push({ key: "protocol", label: "Protocol", state: "ready", detail: `Agent protocol ${node.protocol_version} is supported by this control plane.` });
  }

  if (!node.enabled) {
    steps.push({ key: "health", label: "Agent health", state: "blocked", detail: "The node is disabled; the control plane will not schedule work on it." });
    diagnostics.push("Enable the node only after confirming its inventory, protocol compatibility, and credential status.");
  } else if (node.agent_health === "healthy") {
    steps.push({ key: "health", label: "Agent health", state: "ready", detail: "The node is enabled and the agent credential and protocol are accepted." });
  } else {
    const state: StepState = node.agent_health === "unknown" ? "waiting" : "blocked";
    const detail = node.agent_health === "incompatible"
      ? `Agent health is incompatible (protocol ${node.protocol_version ?? "unknown"}).`
      : node.agent_health === "revoked"
        ? "Agent health is revoked; the node credential is no longer accepted."
        : "The control plane has not confirmed agent health yet.";
    steps.push({ key: "health", label: "Agent health", state, detail });
    diagnostics.push(node.agent_health === "revoked"
      ? "Use the supported node credential recovery flow with a fresh one-time enrollment; the old credential remains revoked."
      : "Check that the node is enabled and that its credential is current. Protocol incompatibility requires a compatible Node Agent release.");
  }

  const telemetryAge = node.telemetry_age_seconds ?? ageSeconds(node.last_telemetry_received_at, now);
  if (!node.last_telemetry_received_at || telemetryAge === null) {
    steps.push({ key: "telemetry", label: "Telemetry", state: "waiting", detail: "No telemetry report has been received yet." });
    diagnostics.push("Check the agent's telemetry publication status and the latest agent connection error.");
  } else if (telemetryAge > TELEMETRY_MAX_AGE_SECONDS) {
    steps.push({ key: "telemetry", label: "Telemetry", state: "blocked", detail: `Telemetry is stale: telemetry age ${formatAge(telemetryAge)} (default freshness limit 90 seconds).` });
    diagnostics.push("Check the configured telemetry freshness limit, telemetry collection, and agent publication errors.");
  } else {
    steps.push({ key: "telemetry", label: "Telemetry", state: "ready", detail: `Telemetry age: ${formatAge(telemetryAge)}.` });
  }

  return { ready: steps.every((step) => step.state === "ready"), steps, diagnostics: [...new Set(diagnostics)] };
}

function ageSeconds(value: string | null | undefined, now: number): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? Math.max(0, Math.floor((now - parsed) / 1000)) : null;
}

function formatAge(seconds: number | null): string {
  if (seconds === null) return "unknown";
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}
