import type { BenchmarkRunCreate, BenchmarkRunHistoryPage, BenchmarkRunResponse, BenchmarkSuite, LabExecutionRunResponse, LabExecutionStartRequest, LabPreflightRequest, LabPreflightResponse, PortfolioInventoryResponse } from "../types";
import type { CreativeResourceAllocation, CreativeResourceAllocationPage, CreativeResourceBindingPage, CreativeResourceReconcile } from "../types";
import type { SelectedComparison, SelectedComparisonCreate, SelectedModelReplacementPreview, CapabilityExperiment } from "../types";
import type { ModelUpdateMonitor, ModelUpdateNotice, ModelUpdateWatch } from "../types";
import type { SecretSlotCatalog, SecretSlotMetadata, SecretSlotMutation, SharedOllamaEstate } from "../types";
import type { ManagedOperatorCatalog, ManagedOperatorChanged, ManagedOperatorIssued, ManagedOperatorRole } from "../types";
import type { AdvisorRecommendation, ArtifactJob, ArtifactSet, CapabilityDeployment, CapabilityContractRecord, CapabilityEstate, CompatibilityAssessment, DeploymentCandidate, DerivedArtifact, DiscoveryAssessment, DiscoveryCandidate, DownloadPlan, EmbeddingMigration, EnrollmentCreated, EnrollmentRequest, EnrollmentSummary, EvaluationCaseResult, EvaluationComparison, EvaluationRun, EvaluationSuite, ExecutionApproval, GatewayInvokeResponse, GatewayRequest, HardwareState, ModelArtifact, ModelComparison, ModelInstallationRationale, ModelRevision, ModelSummary, NodeCredentialCreated, NodeDecommissionPreview, NodeDecommissionResult, NodeLifecycleChange, NodeLifecyclePreview, NodeLifecycleResult, OCRInvokeResponse, Page, PlacementPlan, ProductionApproval, ProductionApprovalCreate, ProjectIntegration, ProjectSummary, RerankingRun, RetrievalCandidatePool, RetrievalPipelineIdentity, RuntimeEnvironment, RuntimeProbe, RuntimeProfile, SchedulerBudget, SchedulerPolicy, ServiceClient, ServiceClientCreated, SpeechTranscriptionResponse, StorageRoot, SystemMetadata, UpstreamSnapshot, VisionEmbeddingResponse } from "../types";
import type { CleanupPlan, LifecycleApproval, LifecycleEvent, LifecycleOperation, LifecyclePolicy, LifecycleSubject, PromotionPlan, RetentionPolicy } from "../types";
import type { MigrationCutoverOperation, MigrationEvent, MigrationPlan, MigrationValidationSnapshot } from "../types";
import type { ActiveSchedulerLeaseInventory, CapacitySnapshot, OperationalAlert, OperationalIncident, OperationsOverview, SLOEvaluation } from "../types";
import type { AuditTimelineQuery, AuditTimelineResponse } from "../types";
import type { UpdatePreflightReport } from "../types";
import type { ArtifactRecovery, BackupCapacityEstimate, BackupSet, RecoveryAsset, RecoveryDashboard, RecoveryPolicy, RecoveryRetentionPreview, RestoreOperation, RestoreOperationEvent, RestorePlan } from "../types";
import { buildProvenance } from "virtual:modelforge-build-provenance";
import type { CredentialHistory } from "../types";
import type { ModelChangeCase, ModelChangeList, ProjectWorkspaceView } from "../model-management-types";

const provenanceDescriptor = Object.getOwnPropertyDescriptor(globalThis, "__MODELFORGE_BUILD_PROVENANCE__");
const hasExactBuildProvenance = (value: unknown): boolean => {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  return candidate.schema_version === buildProvenance.schema_version
    && candidate.target === buildProvenance.target
    && candidate.api_base_url === buildProvenance.api_base_url
    && candidate.binding_sha256 === buildProvenance.binding_sha256;
};

if (provenanceDescriptor === undefined) {
  Object.defineProperty(globalThis, "__MODELFORGE_BUILD_PROVENANCE__", { value: buildProvenance, configurable: false, enumerable: false, writable: false });
} else if (provenanceDescriptor.configurable || provenanceDescriptor.enumerable || provenanceDescriptor.writable || !hasExactBuildProvenance(provenanceDescriptor.value)) {
  throw new Error("Build provenance changed after runtime initialization");
}
const API_BASE = buildProvenance.api_base_url;
const OPERATOR_HEADER = "X-ModelForge-Admin-Token";
const IN_MEMORY_SESSION_REFERENCE = "modelforge:in-memory-operator-session";

export function controlPlaneOriginForAgent(): string {
  const browserOrigin = typeof window === "undefined" ? "" : window.location.origin;
  try {
    return new URL(API_BASE || browserOrigin, browserOrigin || undefined).origin;
  } catch {
    return browserOrigin;
  }
}

let inMemoryOperatorCredential: string | null = null;
let sessionInvalidatedListener: (() => void) | null = null;
let sessionVersion = 0;
let sessionDeadline = 0;
let sessionTimer: ReturnType<typeof setTimeout> | undefined;

export interface OperatorIdentity {
  subject: string;
  role: "viewer" | "operator" | "admin";
  authentication_method: string;
  credential_id: string | null;
  credential_expires_at: string | null;
  server_time: string;
  console_lock_after_seconds: number;
}
export function operatorSessionVersion(): number { return sessionVersion; }
export function operatorSessionDeadline(): number { return sessionDeadline; }
function invalidateOperatorSession(): void { clearOperatorCredential(); sessionInvalidatedListener?.(); }
export function setOperatorCredential(credential: string, locksAt = Date.now() + 900_000): void {
  clearOperatorCredential(); inMemoryOperatorCredential = credential; sessionDeadline = Math.min(locksAt, Date.now() + 900_000);
  sessionTimer = setTimeout(invalidateOperatorSession, Math.max(0, sessionDeadline - Date.now()));
}
export function clearOperatorCredential(): void {
  clearTimeout(sessionTimer); sessionVersion += 1; sessionDeadline = 0; sessionTimer = undefined; inMemoryOperatorCredential = null;
}
export function hasOperatorCredential(): boolean { return inMemoryOperatorCredential !== null; }
export function operatorCredentialReference(): string { return inMemoryOperatorCredential ? IN_MEMORY_SESSION_REFERENCE : ""; }
export function onOperatorSessionInvalidated(listener: () => void): () => void {
  sessionInvalidatedListener = listener; return () => { if (sessionInvalidatedListener === listener) sessionInvalidatedListener = null; };
}
function isPublicCredentialPath(path: string): boolean {
  const pathname = path.split("?", 1)[0];
  return pathname === "/" || pathname === "/api/v1/health/live" || pathname === "/api/v1/health/ready" || pathname === "/api/v1/version" || pathname === "/api/v1/operator/login";
}
function isMachineCredentialPath(path: string): boolean {
  const pathname = path.split("?", 1)[0];
  if (pathname === "/api/v1/agent/enroll" || pathname.startsWith("/api/v1/agent/")) return true;
  if (pathname === "/v1/embeddings") return true;
  return /^\/api\/v1\/(?:capabilities\/[^/]+|capability-experiments\/[^/]+)\/(?:invoke|check)$/.test(pathname);
}
function headerRecord(headers?: HeadersInit): Record<string, string> {
  if (!headers) return {};
  if (headers instanceof Headers) return Object.fromEntries(headers.entries());
  if (Array.isArray(headers)) return Object.fromEntries(headers);
  return { ...headers };
}
function requestHeaders(path: string, headers?: HeadersInit): Record<string, string> {
  if (inMemoryOperatorCredential && Date.now() >= sessionDeadline) {
    invalidateOperatorSession();
    if (!isPublicCredentialPath(path) && !isMachineCredentialPath(path)) throw new ApiError("De console-sessie is verlopen; ontgrendel opnieuw.", 401, {}, "SESSION_EXPIRED");
  }
  const result = headerRecord(headers);
  const hasExplicitOperatorHeader = Object.keys(result).some((name) => name.toLowerCase() === OPERATOR_HEADER.toLowerCase());
  if (!isPublicCredentialPath(path) && !isMachineCredentialPath(path) && inMemoryOperatorCredential && !hasExplicitOperatorHeader) result[OPERATOR_HEADER] = inMemoryOperatorCredential;
  return result;
}
function handleSessionInvalidation(path: string, status: number, version: number): void {
  if (inMemoryOperatorCredential && Date.now() >= sessionDeadline) invalidateOperatorSession();
  if (version !== sessionVersion && !isPublicCredentialPath(path) && !isMachineCredentialPath(path)) throw new ApiError("De operatorsessie is gewijzigd; laad deze weergave opnieuw.", 401, {}, "SESSION_CHANGED");
  if (inMemoryOperatorCredential && !isPublicCredentialPath(path) && !isMachineCredentialPath(path) && status === 401) invalidateOperatorSession();
}

export interface PublicHealth { status: string; version: string; }
export interface PublicRelease {
  name: string;
  version: string;
  release_channel?: string;
  source_commit?: string | null;
  built_at?: string | null;
  image_digest?: string | null;
  compatibility?: {
    schema_revision: string;
    supported_schema_revisions: string[];
    agent_protocol_version: number;
    supported_agent_protocol_versions: number[];
    minimum_upgrade_source: string;
    minimum_postgres_major: number;
  };
}
export type ConfigurationSensitivity = "public" | "internal" | "secret";
export type ConfigurationApplicationMode = "dynamic" | "restart_required";
export type ConfigurationSource = "pydantic_default" | "initialization" | "process_environment" | "dotenv" | "secrets_file" | "runtime_update" | "operator_override";
export interface ConfigurationSetting {
  key: string; environment_variable: string; description: string; sensitivity: ConfigurationSensitivity; scope: "control_plane";
  required_in_production: boolean; application_mode: ConfigurationApplicationMode; editable: boolean; configured: boolean;
  source: ConfigurationSource; value: string | number | boolean | null; display_name: string; category: string; data_type: string;
  default_value: string | number | boolean | null; validation_rules: Record<string, string | number>; consumer: string | null; rollback: string;
}
export interface ConfigurationCatalog { environment: string; read_only: boolean; settings: ConfigurationSetting[]; revision: number; overrides: Record<string, number>; }
export interface ConfigurationChange { expected_revision: number; changes: Record<string, number | null>; }
export interface ConfigurationPreview { expected_revision: number; preview_digest: string; differences: { key: string; before: number; after: number; source_before: ConfigurationSource; source_after: ConfigurationSource }[]; affected_components: string[]; impact: string; rollback: string; overrides: Record<string, number>; }
export interface ConfigurationProposal { change: ConfigurationChange; preview: ConfigurationPreview }
export interface ConfigurationApplied { revision: number; status: "accepted_for_new_requests"; acknowledged_by: string; preview_digest: string; }
export interface ConfigurationRevision { revision: number; previous_revision: number; created_at: string; actor: string; correlation_id: string; overrides: Record<string, number>; preview_digest: string; }
export interface ConfigurationExport { format: string; product: string; source_version: string; overrides: Record<string, number>; secret_slots: string[]; }
export type SelfCheckStatus = "pass" | "warn" | "fail" | "unknown";
export type SelfCheckOverall = "healthy" | "degraded" | "unhealthy";
export type SelfCheckKey =
  | "api" | "database" | "redis" | "manifests" | "storage" | "nodes"
  | "scheduler" | "deployments" | "backup" | "credentials" | "configuration" | "release";
export type SelfCheckActionCode =
  | "none_required" | "review_api_identity" | "check_database" | "check_redis"
  | "review_manifests" | "review_storage" | "review_node_freshness" | "review_scheduler_inputs"
  | "review_deployments" | "verify_backup_payload" | "review_credentials"
  | "complete_configuration" | "verify_release_identity";
export interface SelfCheckNextAction { code: SelfCheckActionCode; summary: string; }
export interface SelfCheckResult {
  key: SelfCheckKey; label: string; status: SelfCheckStatus; summary: string;
  detail?: string | null; evidence: Record<string, unknown>; next_action: SelfCheckNextAction;
}
export interface SelfCheckReport { observed_at: string; overall: SelfCheckOverall; read_only: boolean; checks: SelfCheckResult[]; }

export class ApiError extends Error {
  constructor(message: string, public status: number, public details: Record<string, unknown> = {}, public code?: string, public correlationId?: string) { super(message); }
}
type ErrorEnvelope = { detail?: string; error?: { code?: string; message?: string; correlation_id?: string; details?: Record<string, unknown> }; };
async function failure(response: Response): Promise<ApiError> {
  const payload = await response.json().catch(() => null) as ErrorEnvelope | null;
  const message = payload?.error?.message ?? payload?.detail ?? `${response.status} ${response.statusText}`;
  const correlationId = payload?.error?.correlation_id;
  return new ApiError(correlationId ? `${message} (correlatie-ID ${correlationId})` : message, response.status, payload?.error?.details ?? {}, payload?.error?.code, correlationId);
}
async function decode<T>(response: Response, allowEmpty = false): Promise<T> {
  if (response.status === 204 || response.status === 205) return undefined as T;
  const body = await response.text();
  if (!body) {
    if (allowEmpty) return undefined as T;
    throw new ApiError(`${response.status}-antwoord heeft een lege inhoud`, response.status, {}, "EMPTY_RESPONSE");
  }
  return JSON.parse(body) as T;
}
async function getJson<T>(path: string): Promise<T> {
  const version = sessionVersion;
  const response = await fetch(`${API_BASE}${path}`, { headers: requestHeaders(path), credentials: "omit" });
  handleSessionInvalidation(path, response.status, version);
  if (!response.ok) throw await failure(response);
  const value = await decode<T>(response, false); handleSessionInvalidation(path, response.status, version); return value;
}
async function getNoStoreJson<T>(path: string): Promise<T> {
  const version = sessionVersion;
  const response = await fetch(`${API_BASE}${path}`, { headers: requestHeaders(path), cache: "no-store", credentials: "omit" });
  handleSessionInvalidation(path, response.status, version);
  if (!response.ok) throw await failure(response);
  const value = await decode<T>(response, false); handleSessionInvalidation(path, response.status, version); return value;
}
async function getNoStoreJsonWithHeader<T>(path: string, headerName: string): Promise<{ value: T; headerValue: string | null }> {
  const version = sessionVersion;
  const response = await fetch(`${API_BASE}${path}`, { headers: requestHeaders(path), cache: "no-store", credentials: "omit" });
  handleSessionInvalidation(path, response.status, version);
  if (!response.ok) throw await failure(response);
  const value = await decode<T>(response, false);
  handleSessionInvalidation(path, response.status, version);
  return { value, headerValue: response.headers.get(headerName) };
}
async function requestJson<T>(path: string, init: RequestInit, allowEmpty = false): Promise<T> {
  const version = sessionVersion;
  const response = await fetch(`${API_BASE}${path}`, { ...init, credentials: "omit", headers: requestHeaders(path, { "Content-Type": "application/json", ...headerRecord(init.headers) }) });
  handleSessionInvalidation(path, response.status, version);
  if (!response.ok) throw await failure(response);
  const value = await decode<T>(response, allowEmpty); handleSessionInvalidation(path, response.status, version); return value;
}
async function postJson<T>(path: string): Promise<T> {
  const version = sessionVersion;
  const response = await fetch(`${API_BASE}${path}`, { method: "POST", headers: requestHeaders(path), credentials: "omit" });
  handleSessionInvalidation(path, response.status, version);
  if (!response.ok) throw await failure(response);
  const value = await decode<T>(response, false); handleSessionInvalidation(path, response.status, version); return value;
}
async function adminRequestJson<T>(path: string, adminToken: string, init: RequestInit = {}): Promise<T> {
  return requestJson<T>(path, { ...init, headers: { ...(adminToken && adminToken !== IN_MEMORY_SESSION_REFERENCE ? { [OPERATOR_HEADER]: adminToken } : {}), ...headerRecord(init.headers) } });
}
const PROJECT_WORKSPACE_PAGE_SIZE = 100;
const MODEL_CHANGE_PAGE_SIZE = 100;
async function projectWorkspace(): Promise<ProjectWorkspaceView[]> {
  const projects: ProjectWorkspaceView[] = [];
  let afterKey: string | undefined;
  while (true) {
    const query = new URLSearchParams({ limit: String(PROJECT_WORKSPACE_PAGE_SIZE) });
    if (afterKey !== undefined) query.set("after_key", afterKey);
    const page = await getJson<ProjectWorkspaceView[]>(`/api/v1/project-workspace?${query.toString()}`);
    projects.push(...page);
    if (page.length < PROJECT_WORKSPACE_PAGE_SIZE) return projects;
    const nextAfterKey = page[page.length - 1]?.key;
    if (!nextAfterKey || (afterKey !== undefined && nextAfterKey <= afterKey)) {
      throw new ApiError("De paginering van de projectlijst schoot niet op", 502, {}, "PAGINATION_STALLED");
    }
    afterKey = nextAfterKey;
  }
}
async function modelChanges(projectKey = "", status = ""): Promise<ModelChangeList> {
  const items: ModelChangeCase[] = [];
  const seenIds = new Set<string>();
  let offset = 0;
  let expectedTotal: number | undefined;
  while (true) {
    const query = new URLSearchParams({ limit: String(MODEL_CHANGE_PAGE_SIZE), offset: String(offset) });
    if (projectKey) query.set("project_key", projectKey);
    if (status) query.set("status", status);
    const page = await getJson<ModelChangeList>(`/api/v1/project-workspace/changes?${query.toString()}`);
    if (page.items.length > MODEL_CHANGE_PAGE_SIZE || !Number.isInteger(page.total) || page.total < 0) {
      throw new ApiError("De paginering van de modelwijzigingen gaf een ongeldige pagina terug", 502, {}, "PAGINATION_INVALID");
    }
    if (expectedTotal !== undefined && page.total !== expectedTotal) {
      throw new ApiError("De lijst met modelwijzigingen veranderde tijdens het laden. Probeer opnieuw om een consistente lijst te laden.", 409, {}, "PAGINATION_CHANGED");
    }
    expectedTotal = page.total;
    if (page.items.length === 0) {
      if (offset < page.total) {
        throw new ApiError("De paginering van de modelwijzigingen schoot niet op", 502, {}, "PAGINATION_STALLED");
      }
      return { items, total: page.total };
    }
    if (offset + page.items.length > page.total) {
      throw new ApiError("De lijst met modelwijzigingen veranderde tijdens het laden. Probeer opnieuw om een consistente lijst te laden.", 409, {}, "PAGINATION_CHANGED");
    }
    for (const item of page.items) {
      if (typeof item.id !== "string" || !item.id || seenIds.has(item.id)) {
        throw new ApiError("De lijst met modelwijzigingen verschoof tijdens het laden. Probeer opnieuw om een consistente lijst te laden.", 409, {}, "PAGINATION_CHANGED");
      }
      seenIds.add(item.id);
    }
    items.push(...page.items);
    offset += page.items.length;
    if (offset === page.total) {
      if (seenIds.size !== page.total) {
        throw new ApiError("De lijst met modelwijzigingen verschoof tijdens het laden. Probeer opnieuw om een consistente lijst te laden.", 409, {}, "PAGINATION_CHANGED");
      }
      return { items, total: page.total };
    }
  }
}

export const api = {
  portfolioInventory: () => getJson<PortfolioInventoryResponse>("/api/v1/portfolio"),
  creativeResourceAllocations: (adminToken: string, state = "", offset = 0) => adminRequestJson<CreativeResourceAllocationPage>(`/api/v1/operator/creative-resource/allocations?limit=100&offset=${offset}${state ? `&state=${encodeURIComponent(state)}` : ""}`, adminToken),
  creativeResourceBindings: (adminToken: string, offset = 0) => adminRequestJson<CreativeResourceBindingPage>(`/api/v1/operator/creative-resource/resources?limit=200&offset=${offset}`, adminToken),
  reconcileCreativeResourceAllocation: (id: string, body: CreativeResourceReconcile, adminToken: string) => adminRequestJson<CreativeResourceAllocation>(`/api/v1/operator/creative-resource/allocations/${encodeURIComponent(id)}/reconcile`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  modelUpdateMonitor: () => getJson<ModelUpdateMonitor>("/api/v1/model-updates/monitor"),
  changeModelUpdateWatch: (id: string, body: { expected_version: number; expected_baseline_revision_id: string; baseline_revision_id: string; enabled: boolean; reason: string }) => requestJson<ModelUpdateWatch>(`/api/v1/model-updates/watches/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(body) }),
  modelUpdateWatches: (offset = 0) => getJson<ModelUpdateWatch[]>(`/api/v1/model-updates/watches?limit=100&offset=${offset}`),
  createModelUpdateWatch: (body: { model_id: string; upstream_ref: string; baseline_revision_id: string }) => requestJson<ModelUpdateWatch>("/api/v1/model-updates/watches", { method: "POST", body: JSON.stringify(body) }),
  checkModelUpdateWatch: (id: string) => requestJson<ModelUpdateWatch>(`/api/v1/model-updates/watches/${encodeURIComponent(id)}/check`, { method: "POST" }),
  modelUpdateNotices: (offset = 0) => getJson<ModelUpdateNotice[]>(`/api/v1/model-updates/notices?limit=100&offset=${offset}`),
  dismissModelUpdateNotice: (id: string) => requestJson<ModelUpdateNotice>(`/api/v1/model-updates/notices/${encodeURIComponent(id)}/dismiss`, { method: "POST" }),
  managedOperators: () => getJson<ManagedOperatorCatalog>("/api/v1/operator/managed-identities"),
  issueManagedOperator: (body: { slug: string; role: ManagedOperatorRole; expires_in_days: number; expected_revision: number; reason: string }) => requestJson<ManagedOperatorIssued>("/api/v1/operator/managed-identities", { method: "POST", body: JSON.stringify(body) }),
  rotateManagedOperator: (slug: string, body: { expected_version: number; expires_in_days: number; overlap_seconds: number; reason: string }) => requestJson<ManagedOperatorIssued>(`/api/v1/operator/managed-identities/${encodeURIComponent(slug)}/rotate`, { method: "POST", body: JSON.stringify(body) }),
  updateManagedOperator: (slug: string, body: { expected_version: number; role: ManagedOperatorRole; enabled: boolean; reason: string }) => requestJson<ManagedOperatorChanged>(`/api/v1/operator/managed-identities/${encodeURIComponent(slug)}`, { method: "PATCH", body: JSON.stringify(body) }),
  revokeManagedOperator: (slug: string, body: { expected_version: number; confirm_subject: string; reason: string }) => requestJson<ManagedOperatorChanged>(`/api/v1/operator/managed-identities/${encodeURIComponent(slug)}/revoke`, { method: "POST", body: JSON.stringify(body) }),
  loginWithPassword: async (password: string) => {
    const response = await fetch(`${API_BASE}/api/v1/operator/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password }), cache: "no-store", credentials: "omit" });
    if (!response.ok) throw new ApiError(response.status === 429 ? "Te veel aanmeldpogingen. Probeer het over een minuut opnieuw." : response.status === 401 ? "Onjuist wachtwoord." : "Aanmelden met een wachtwoord is niet beschikbaar. Probeer het later opnieuw.", response.status, {});
    const session = await response.json() as { access_token?: unknown; expires_at?: unknown; expires_in?: unknown; token_type?: unknown };
    if (typeof session.access_token !== "string" || !session.access_token.startsWith("mfpw_") || session.access_token.length > 2048 || session.token_type !== "bearer" || typeof session.expires_at !== "string" || !Number.isFinite(Date.parse(session.expires_at)) || typeof session.expires_in !== "number" || !Number.isInteger(session.expires_in) || session.expires_in <= 0 || session.expires_in > 900) throw new Error("Ongeldig antwoord voor de operatorsessie");
    return { access_token: session.access_token, expires_at: new Date(Date.now() + session.expires_in * 1000).toISOString() };
  },
  liveness: () => getJson<PublicHealth>("/api/v1/health/live"),
  version: () => getJson<PublicRelease>("/api/v1/version"),
  verifyOperatorCredential: (credential: string) => adminRequestJson<OperatorIdentity>("/api/v1/operator/identity", credential),
  system: () => getJson<SystemMetadata>("/api/v1/system"),
  secretSlots: () => getJson<SecretSlotCatalog>("/api/v1/configuration/secret-slots"),
  mutateSecretSlot: ({ action, ...body }: SecretSlotMutation) => requestJson<SecretSlotMetadata>(`/api/v1/configuration/secret-slots/huggingface_control_plane/${action}`, { method: "POST", body: JSON.stringify(body) }),
  configurationSettings: () => getJson<ConfigurationCatalog>("/api/v1/configuration/settings"),
  configurationPreview: (change: ConfigurationChange) => requestJson<ConfigurationPreview>("/api/v1/configuration/preview", { method: "POST", body: JSON.stringify(change) }),
  configurationApply: (proposal: ConfigurationProposal) => requestJson<ConfigurationApplied>("/api/v1/configuration/apply", { method: "POST", body: JSON.stringify({ ...proposal.change, preview_digest: proposal.preview.preview_digest, confirm: true }) }),
  configurationHistory: () => getJson<ConfigurationRevision[]>("/api/v1/configuration/history"),
  configurationRollbackPreview: (revision: number, expected_revision: number) => requestJson<ConfigurationProposal>(`/api/v1/configuration/revisions/${revision}/preview`, { method: "POST", body: JSON.stringify({ expected_revision }) }),
  configurationExport: () => getJson<ConfigurationExport>("/api/v1/configuration/export"),
  configurationImportPreview: (document: unknown, expected_revision: number) => requestJson<ConfigurationProposal>("/api/v1/configuration/import/preview", { method: "POST", body: JSON.stringify({ document, expected_revision }) }),
  models: (query = "page=1&page_size=20") => getJson<Page<ModelSummary>>(`/api/v1/models?${query}`),
  model: (id: string) => getJson<ModelSummary>(`/api/v1/models/${id}`),
  createModel: (body: unknown) => requestJson<ModelSummary>("/api/v1/models", { method: "POST", body: JSON.stringify(body) }),
  updateModel: (id: string, body: unknown) => requestJson<ModelSummary>(`/api/v1/models/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deprecateModel: (id: string) => requestJson<ModelSummary>(`/api/v1/models/${id}/deprecate`, { method: "POST" }),
  archiveModel: (id: string) => requestJson<ModelSummary>(`/api/v1/models/${id}/archive`, { method: "POST" }),
  deleteModel: (id: string) => requestJson<void>(`/api/v1/models/${id}`, { method: "DELETE" }, true),
  revisions: (modelId: string) => getJson<Page<ModelRevision>>(`/api/v1/models/${modelId}/revisions?page=1&page_size=100`),
  createRevision: (modelId: string, body: unknown) => requestJson<ModelRevision>(`/api/v1/models/${modelId}/revisions`, { method: "POST", body: JSON.stringify(body) }),
  deleteRevision: (id: string) => requestJson<void>(`/api/v1/revisions/${id}`, { method: "DELETE" }, true),
  artifacts: (revisionId: string) => getJson<Page<ModelArtifact>>(`/api/v1/revisions/${revisionId}/artifacts?page=1&page_size=100`),
  createArtifact: (revisionId: string, body: unknown) => requestJson<ModelArtifact>(`/api/v1/revisions/${revisionId}/artifacts`, { method: "POST", body: JSON.stringify(body) }),
  deleteArtifact: (id: string) => requestJson<void>(`/api/v1/artifacts/${id}`, { method: "DELETE" }, true),
  derivedArtifacts: (revisionId: string) => getJson<Page<DerivedArtifact>>(`/api/v1/revisions/${revisionId}/derived-artifacts?page=1&page_size=100`),
  discoverySearch: (body: unknown) => requestJson<DiscoveryCandidate[]>("/api/v1/discovery/search", { method: "POST", body: JSON.stringify(body) }),
  refreshUpstream: (modelId: string, revision = "main") => requestJson<UpstreamSnapshot>(`/api/v1/models/${modelId}/refresh-upstream`, { method: "POST", body: JSON.stringify({ revision }) }),
  upstream: (modelId: string) => getJson<UpstreamSnapshot>(`/api/v1/models/${modelId}/upstream`),
  artifactSets: (revisionId: string) => getJson<ArtifactSet[]>(`/api/v1/revisions/${revisionId}/artifact-sets`),
  storageRoots: () => getJson<StorageRoot[]>("/api/v1/storage-roots"),
  createDownloadPlan: (body: unknown) => requestJson<DownloadPlan>("/api/v1/download-plans", { method: "POST", body: JSON.stringify(body) }),
  approveDownloadPlan: (id: string) => requestJson<DownloadPlan>(`/api/v1/download-plans/${id}/approve`, { method: "POST" }),
  executeDownloadPlan: (id: string) => requestJson<ArtifactJob>(`/api/v1/download-plans/${id}/execute`, { method: "POST" }),
  artifactJobs: () => getJson<ArtifactJob[]>("/api/v1/artifact-jobs"),
  cancelArtifactJob: (id: string) => requestJson<ArtifactJob>(`/api/v1/artifact-jobs/${id}/cancel`, { method: "POST" }),
  retryArtifactJob: (id: string) => requestJson<ArtifactJob>(`/api/v1/artifact-jobs/${id}/retry`, { method: "POST" }),
  projects: () => getJson<ProjectSummary[]>("/api/v1/projects"),
  projectWorkspace,
  createProject: (body: unknown) => requestJson<ProjectWorkspaceView>("/api/v1/project-workspace", { method: "POST", body: JSON.stringify(body) }),
  bindProject: (key: string, body: unknown) => requestJson<ProjectWorkspaceView>(`/api/v1/project-workspace/${encodeURIComponent(key)}/requirements`, { method: "POST", body: JSON.stringify(body) }),
  modelChanges,
  openModelChangeForBinding: (projectKey: string, projectBindingId: string) => {
    const query = new URLSearchParams({
      limit: "1", offset: "0", project_key: projectKey,
      project_binding_id: projectBindingId, open_only: "true",
    });
    return getJson<ModelChangeList>(`/api/v1/project-workspace/changes?${query.toString()}`);
  },
  modelChange: (id: string) => getJson<ModelChangeCase>(`/api/v1/project-workspace/changes/${encodeURIComponent(id)}`),
  createModelChange: (projectBindingId: string, reason = "Model verbeteren") => requestJson<ModelChangeCase>("/api/v1/project-workspace/changes", { method: "POST", body: JSON.stringify({ project_binding_id: projectBindingId, reason }) }),
  linkModelChangeCandidate: (id: string, body: Record<string, unknown>) => requestJson<ModelChangeCase>(`/api/v1/project-workspace/changes/${encodeURIComponent(id)}/candidate`, { method: "PUT", body: JSON.stringify(body) }),
  linkModelChangeEvidence: (id: string, body: Record<string, unknown>) => requestJson<ModelChangeCase>(`/api/v1/project-workspace/changes/${encodeURIComponent(id)}/evidence`, { method: "PUT", body: JSON.stringify(body) }),
  refreshModelChange: (id: string, expectedVersion: number) => requestJson<ModelChangeCase>(`/api/v1/project-workspace/changes/${encodeURIComponent(id)}/refresh?expected_version=${expectedVersion}`, { method: "POST" }),
  rejectModelChange: (id: string, expectedVersion: number, reason: string) => requestJson<ModelChangeCase>(`/api/v1/project-workspace/changes/${encodeURIComponent(id)}/reject`, { method: "POST", body: JSON.stringify({ expected_version: expectedVersion, reason }) }),
  credentialHistory: (id: string) => getJson<CredentialHistory[]>(`/api/v1/admin/service-clients/${id}/credentials`),
  rotateProjectCredential: (id: string, body: unknown) => requestJson<ServiceClientCreated>(`/api/v1/admin/service-clients/${id}/credentials/rotate`, { method: "POST", body: JSON.stringify(body) }),
  revokeProjectCredential: (id: string, body: unknown) => requestJson<ServiceClient>(`/api/v1/admin/service-clients/${id}/credentials/revoke`, { method: "POST", body: JSON.stringify(body) }),
  checkProjectCredential: (capability: string, credential: string) => requestJson<{ client_id: string; project_key: string | null; capability: string; correlation_id: string }>(`/api/v1/capabilities/${encodeURIComponent(capability)}/check`, { headers: { Authorization: `Bearer ${credential}` } }),
  invokeProjectCapability: (capability: string, credential: string, body: unknown) => requestJson<unknown>(`/api/v1/capabilities/${encodeURIComponent(capability)}/invoke`, { method: "POST", headers: { Authorization: `Bearer ${credential}` }, body: JSON.stringify(body) }),
  projectIntegrations: () => getJson<ProjectIntegration[]>("/api/v1/project-integrations"),
  hardware: () => getJson<HardwareState>("/api/v1/hardware"),
  refreshHardware: () => postJson<HardwareState>("/api/v1/hardware/refresh"),
  createEnrollment: (request: EnrollmentRequest, adminToken: string) => adminRequestJson<EnrollmentCreated>("/api/v1/admin/node-enrollments", adminToken, { method: "POST", cache: "no-store", body: JSON.stringify(request) }),
  nodeEnrollments: (adminToken: string) => adminRequestJson<EnrollmentSummary[]>("/api/v1/admin/node-enrollments", adminToken, { cache: "no-store" }),
  revokeEnrollment: (enrollmentId: string, adminToken: string) => adminRequestJson<unknown>(`/api/v1/admin/node-enrollments/${encodeURIComponent(enrollmentId)}`, adminToken, { method: "DELETE", cache: "no-store" }),
  previewNodeDecommission: (nodeId: string, adminToken: string) => adminRequestJson<NodeDecommissionPreview>(`/api/v1/admin/hardware/nodes/${nodeId}/decommission/preview`, adminToken, { method: "POST" }),
  decommissionNode: (nodeId: string, body: unknown, adminToken: string) => adminRequestJson<NodeDecommissionResult>(`/api/v1/admin/hardware/nodes/${nodeId}/decommission`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  previewNodeLifecycle: (nodeId: string, target_enabled: boolean, adminToken: string) => adminRequestJson<NodeLifecyclePreview>(`/api/v1/admin/hardware/nodes/${nodeId}/lifecycle/preview`, adminToken, { method: "POST", body: JSON.stringify({ target_enabled }) }),
  changeNodeLifecycle: (nodeId: string, body: NodeLifecycleChange, adminToken: string) => adminRequestJson<NodeLifecycleResult>(`/api/v1/admin/hardware/nodes/${nodeId}/lifecycle`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  rotateNodeCredential: (nodeId: string, adminToken: string) => adminRequestJson<NodeCredentialCreated>(`/api/v1/admin/hardware/nodes/${nodeId}/credential/rotate`, adminToken, { method: "POST", cache: "no-store" }),
  runtimeEnvironments: () => getJson<RuntimeEnvironment[]>("/api/v1/runtime-environments"),
  runtimeProfiles: () => getJson<RuntimeProfile[]>("/api/v1/runtime-profiles"),
  compatibilityAssessments: () => getJson<CompatibilityAssessment[]>("/api/v1/compatibility-assessments"),
  assessCompatibility: (artifactSetId: string, runtimeProfileId: string, computeNodeId: string) => requestJson<CompatibilityAssessment>(`/api/v1/artifact-sets/${artifactSetId}/compatibility-assessments`, { method: "POST", body: JSON.stringify({ runtime_profile_id: runtimeProfileId, compute_node_id: computeNodeId }) }),
  executionApprovals: () => getJson<ExecutionApproval[]>("/api/v1/execution-approvals"),
  approveLabExecution: (artifactSetId: string, approvedBy: string, reason: string) => requestJson<ExecutionApproval>(`/api/v1/artifact-sets/${artifactSetId}/execution-approvals`, { method: "POST", body: JSON.stringify({ scope: "lab_execution", approved_by: approvedBy, reason }) }),
  runtimeProbes: () => getJson<RuntimeProbe[]>("/api/v1/runtime-probes"),
  startRuntimeProbe: (compatibilityAssessmentId: string, executionApprovalId: string) => requestJson<RuntimeProbe>("/api/v1/runtime-probes", { method: "POST", body: JSON.stringify({ compatibility_assessment_id: compatibilityAssessmentId, execution_approval_id: executionApprovalId, input_text: "ModelForge runtime compatibility probe" }) }),
  cancelRuntimeProbe: (probeId: string) => requestJson<RuntimeProbe>(`/api/v1/runtime-probes/${probeId}/cancel`, { method: "POST" }),
  labPreflight: (body: LabPreflightRequest) => requestJson<LabPreflightResponse>("/api/v1/lab/preflight", { method: "POST", cache: "no-store", body: JSON.stringify(body) }),
  startLabRun: (body: LabExecutionStartRequest, idempotencyKey: string) => requestJson<LabExecutionRunResponse>("/api/v1/lab/runs", { method: "POST", cache: "no-store", headers: { "Idempotency-Key": idempotencyKey }, body: JSON.stringify(body) }),
  labRun: (id: string) => getNoStoreJson<LabExecutionRunResponse>(`/api/v1/lab/runs/${encodeURIComponent(id)}`),
  cancelLabRun: (id: string) => requestJson<LabExecutionRunResponse>(`/api/v1/lab/runs/${encodeURIComponent(id)}/cancel`, { method: "POST", cache: "no-store" }),
  benchmarkSuites: () => getNoStoreJson<BenchmarkSuite[]>("/api/v1/lab/benchmark-suites"),
  benchmarkRuns: () => getNoStoreJson<BenchmarkRunResponse[]>("/api/v1/lab/benchmark-runs?limit=50"),
  benchmarkRunHistoryPage: (cursor?: string): Promise<BenchmarkRunHistoryPage> => {
    const query = new URLSearchParams({ limit: "50" });
    if (cursor) query.set("cursor", cursor);
    return getNoStoreJsonWithHeader<BenchmarkRunResponse[]>(`/api/v1/lab/benchmark-runs?${query}`, "X-Next-Cursor")
      .then(({ value, headerValue }) => ({ runs: value, nextCursor: headerValue || null }));
  },
  benchmarkRun: (id: string) => getNoStoreJson<BenchmarkRunResponse>(`/api/v1/lab/benchmark-runs/${encodeURIComponent(id)}`),
  startBenchmarkRun: (body: BenchmarkRunCreate, idempotencyKey: string) => requestJson<BenchmarkRunResponse>("/api/v1/lab/benchmark-runs", { method: "POST", cache: "no-store", headers: { "Idempotency-Key": idempotencyKey }, body: JSON.stringify(body) }),
  cancelBenchmarkRun: (id: string) => requestJson<BenchmarkRunResponse>(`/api/v1/lab/benchmark-runs/${encodeURIComponent(id)}/cancel`, { method: "POST", cache: "no-store" }),
  deploymentCandidates: () => getJson<DeploymentCandidate[]>("/api/v1/deployment-candidates"),
  capabilityContracts: () => getJson<CapabilityContractRecord[]>("/api/v1/capabilities"),
  capabilityDeployments: () => getJson<CapabilityDeployment[]>("/api/v1/capability-deployments"),
  capabilityEstate: () => getJson<CapabilityEstate[]>("/api/v1/capability-estate"),
  installationRationale: () => getJson<ModelInstallationRationale[]>("/api/v1/models/installation-rationale"),
  sharedOllama: () => getJson<SharedOllamaEstate>("/api/v1/models/shared-ollama"),
  scheduler: () => getJson<SchedulerBudget[]>("/api/v1/scheduler"),
  schedulerPolicy: (adminToken: string) => adminRequestJson<SchedulerPolicy>("/api/v1/admin/scheduler/policy", adminToken),
  updateSchedulerPolicy: (labPaused: boolean, adminToken: string) => adminRequestJson<SchedulerPolicy>("/api/v1/admin/scheduler/policy", adminToken, { method: "PUT", body: JSON.stringify({ lab_paused: labPaused }) }),
  placementHistory: (adminToken: string) => adminRequestJson<PlacementPlan[]>("/api/v1/admin/scheduler/placements?limit=100", adminToken),
  dryRunPlacement: (deploymentId: string, priority: string, adminToken: string) => adminRequestJson<PlacementPlan>(`/api/v1/admin/scheduler/placements/${deploymentId}/dry-run`, adminToken, { method: "POST", body: JSON.stringify({ priority }) }),
  updateResidencyPolicy: (deploymentId: string, residencyPolicy: string, adminToken: string) => adminRequestJson<CapabilityDeployment>(`/api/v1/admin/capability-deployments/${deploymentId}/residency-policy`, adminToken, { method: "PUT", body: JSON.stringify({ residency_policy: residencyPolicy, keep_warm_seconds: 900 }) }),
  gatewayRequests: (adminToken: string) => adminRequestJson<GatewayRequest[]>("/api/v1/gateway/requests?limit=100", adminToken),
  serviceClients: (adminToken: string) => adminRequestJson<ServiceClient[]>("/api/v1/admin/service-clients", adminToken),
  productionApprovals: (adminToken: string) => adminRequestJson<ProductionApproval[]>("/api/v1/admin/production-approvals", adminToken),
  createServiceClient: (body: unknown, adminToken: string) => adminRequestJson<ServiceClientCreated>("/api/v1/admin/service-clients", adminToken, { method: "POST", body: JSON.stringify(body) }),
  revokeServiceCredential: (clientId: string, adminToken: string) => adminRequestJson<ServiceClient>(`/api/v1/admin/service-clients/${clientId}/credential`, adminToken, { method: "DELETE" }),
  approveProduction: (candidateId: string, body: ProductionApprovalCreate, adminToken: string) => adminRequestJson<ProductionApproval>(`/api/v1/admin/deployment-candidates/${candidateId}/production-approvals`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  promoteCandidate: (candidateId: string, body: unknown, adminToken: string) => adminRequestJson<CapabilityDeployment>(`/api/v1/admin/deployment-candidates/${candidateId}/promote`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  unloadDeployment: (deploymentId: string, adminToken: string) => adminRequestJson<CapabilityDeployment>(`/api/v1/admin/capability-deployments/${deploymentId}/unload`, adminToken, { method: "POST" }),
  invokeEmbedding: (input: string, credential: string) => requestJson<GatewayInvokeResponse>("/api/v1/capabilities/rag.embedding@1/invoke", { method: "POST", headers: { Authorization: `Bearer ${credential}` }, body: JSON.stringify({ input }) }),
  invokeOcr: (contentBase64: string, mediaType: "image/png" | "image/jpeg", credential: string) => requestJson<OCRInvokeResponse>("/api/v1/capabilities/document.ocr@1/invoke", { method: "POST", headers: { Authorization: `Bearer ${credential}` }, body: JSON.stringify({ content_base64: contentBase64, media_type: mediaType, language_hint: "auto" }) }),
  invokeVisionEmbedding: (imageBase64: string, mediaType: "image/png" | "image/jpeg", credential: string) => requestJson<VisionEmbeddingResponse>("/api/v1/capabilities/vision.embedding@1/invoke", { method: "POST", headers: { Authorization: `Bearer ${credential}` }, body: JSON.stringify({ items: [{ image_base64: imageBase64, media_type: mediaType }] }) }),
  invokeTranscription: (audioBase64: string, credential: string) => requestJson<SpeechTranscriptionResponse>("/api/v1/capabilities/speech.transcription@1/invoke", { method: "POST", headers: { Authorization: `Bearer ${credential}` }, body: JSON.stringify({ audio_base64: audioBase64, media_type: "audio/wav", language: "auto" }) }),
  evaluationSuites: () => getJson<EvaluationSuite[]>("/api/v1/evaluation-suites"),
  capabilityExperiments: () => getJson<CapabilityExperiment[]>("/api/v1/capability-experiments"),
  selectedComparisons: (binding: string, offset = 0) => getJson<{ items: SelectedComparison[]; total: number }>(`/api/v1/selected-model-comparisons?project_binding_id=${encodeURIComponent(binding)}&limit=50&offset=${offset}`),
  selectedModelReplacementPreview: (id: string) => requestJson<SelectedModelReplacementPreview>(`/api/v1/selected-model-comparisons/${encodeURIComponent(id)}/replacement-preview`, { method: "GET", cache: "no-store" }),
  createSelectedComparison: (body: SelectedComparisonCreate) => requestJson<SelectedComparison>("/api/v1/selected-model-comparisons", { method: "POST", body: JSON.stringify(body) }),
  cancelSelectedComparison: (id: string, version: number) => requestJson<SelectedComparison>(`/api/v1/selected-model-comparisons/${encodeURIComponent(id)}/cancel`, { method: "POST", body: JSON.stringify({ expected_version: version }) }),
  evaluationRuns: () => getJson<EvaluationRun[]>("/api/v1/evaluation-runs"),
  evaluationCases: (runId: string) => getJson<EvaluationCaseResult[]>(`/api/v1/evaluation-runs/${runId}/cases`),
  evaluationComparison: (comparisonId: string) => getJson<EvaluationComparison>(`/api/v1/evaluation-comparisons/${comparisonId}`),
  evaluationComparisons: () => getJson<EvaluationComparison[]>("/api/v1/evaluation-comparisons"),
  retrievalCandidatePools: () => getJson<RetrievalCandidatePool[]>("/api/v1/retrieval-candidate-pools"),
  retrievalPipelineIdentities: () => getJson<RetrievalPipelineIdentity[]>("/api/v1/retrieval-pipeline-identities"),
  rerankingRuns: () => getJson<RerankingRun[]>("/api/v1/reranking-runs"),
  discoveryAssessments: () => getJson<DiscoveryAssessment[]>("/api/v1/discovery-assessments"),
  modelComparisons: () => getJson<ModelComparison[]>("/api/v1/model-comparisons"),
  recommendations: () => getJson<AdvisorRecommendation[]>("/api/v1/recommendations"),
  embeddingMigrations: () => getJson<EmbeddingMigration[]>("/api/v1/embedding-migrations"),
  lifecyclePolicies: (adminToken: string) => adminRequestJson<LifecyclePolicy[]>("/api/v1/admin/lifecycle/approval-policies", adminToken),
  lifecycleSubjects: (adminToken: string) => adminRequestJson<LifecycleSubject[]>("/api/v1/admin/lifecycle/subjects", adminToken),
  lifecycleApprovals: (adminToken: string) => adminRequestJson<LifecycleApproval[]>("/api/v1/admin/lifecycle/approval-requests", adminToken),
  createLifecycleApproval: (body: unknown, adminToken: string) => adminRequestJson<LifecycleApproval>("/api/v1/admin/lifecycle/approval-requests", adminToken, { method: "POST", body: JSON.stringify(body) }),
  decideLifecycleApproval: (id: string, action: "approve" | "reject" | "revoke", body: unknown, adminToken: string) => adminRequestJson<LifecycleApproval>(`/api/v1/admin/lifecycle/approval-requests/${id}/${action}`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  lifecyclePlans: (adminToken: string) => adminRequestJson<PromotionPlan[]>("/api/v1/admin/lifecycle/promotion-plans", adminToken),
  createLifecyclePlan: (body: unknown, adminToken: string) => adminRequestJson<PromotionPlan>("/api/v1/admin/lifecycle/promotion-plans", adminToken, { method: "POST", body: JSON.stringify(body) }),
  approveLifecyclePlan: (id: string, body: unknown, adminToken: string) => adminRequestJson<PromotionPlan>(`/api/v1/admin/lifecycle/promotion-plans/${id}/approve`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  executeLifecyclePlan: (id: string, body: unknown, adminToken: string) => adminRequestJson<LifecycleOperation>(`/api/v1/admin/lifecycle/promotion-plans/${id}/execute`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  lifecycleOperations: (adminToken: string) => adminRequestJson<LifecycleOperation[]>("/api/v1/admin/lifecycle/operations", adminToken),
  observeLifecycleCanary: (id: string, body: unknown, adminToken: string) => adminRequestJson<LifecycleOperation>(`/api/v1/admin/lifecycle/operations/${id}/canary`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  commitLifecycleOperation: (id: string, body: unknown, adminToken: string) => adminRequestJson<LifecycleOperation>(`/api/v1/admin/lifecycle/operations/${id}/commit`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  rollbackLifecycleOperation: (id: string, body: unknown, adminToken: string) => adminRequestJson<LifecycleOperation>(`/api/v1/admin/lifecycle/operations/${id}/rollback`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  lifecycleRetentionPolicies: (adminToken: string) => adminRequestJson<RetentionPolicy[]>("/api/v1/admin/lifecycle/retention-policies", adminToken),
  lifecycleCleanupPlans: (adminToken: string) => adminRequestJson<CleanupPlan[]>("/api/v1/admin/lifecycle/cleanup-plans", adminToken),
  createLifecycleCleanupPlan: (body: unknown, adminToken: string) => adminRequestJson<CleanupPlan>("/api/v1/admin/lifecycle/cleanup-plans", adminToken, { method: "POST", body: JSON.stringify(body) }),
  executeLifecycleCleanupPlan: (id: string, body: unknown, adminToken: string) => adminRequestJson<CleanupPlan>(`/api/v1/admin/lifecycle/cleanup-plans/${id}/execute`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  lifecycleEvents: (adminToken: string) => adminRequestJson<LifecycleEvent[]>("/api/v1/admin/lifecycle/events?limit=500", adminToken),
  migrationPlans: (adminToken: string, limit?: number) => adminRequestJson<MigrationPlan[]>(`/api/v1/admin/migrations/plans${limit === undefined ? "" : `?limit=${limit}`}`, adminToken),
  createMigrationPlan: (body: unknown, adminToken: string) => adminRequestJson<MigrationPlan>("/api/v1/admin/migrations/plans", adminToken, { method: "POST", body: JSON.stringify(body) }),
  migrationValidations: (planId: string, adminToken: string) => adminRequestJson<MigrationValidationSnapshot[]>(`/api/v1/admin/migrations/plans/${planId}/validation`, adminToken),
  migrationCutovers: (adminToken: string) => adminRequestJson<MigrationCutoverOperation[]>("/api/v1/admin/migrations/cutovers", adminToken),
  migrationEvents: (adminToken: string) => adminRequestJson<MigrationEvent[]>("/api/v1/admin/migrations/events?limit=500", adminToken),
  startMigrationBackfill: (planId: string, body: unknown, adminToken: string) => adminRequestJson<MigrationPlan>(`/api/v1/admin/migrations/plans/${planId}/backfill/start`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  pauseMigrationBackfill: (planId: string, body: unknown, adminToken: string) => adminRequestJson<MigrationPlan>(`/api/v1/admin/migrations/plans/${planId}/backfill/pause`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  cancelMigration: (planId: string, body: unknown, adminToken: string) => adminRequestJson<MigrationPlan>(`/api/v1/admin/migrations/plans/${planId}/cancel`, adminToken, { method: "POST", body: JSON.stringify(body) }),
  operationsOverview: (adminToken: string) => adminRequestJson<OperationsOverview>("/api/v1/admin/operations/overview", adminToken),
  auditTimeline: (query: AuditTimelineQuery, adminToken: string) => {
    const params = new URLSearchParams();
    for (const key of ["principal", "action", "resource", "outcome", "occurred_after", "occurred_before", "correlation_id"] as const) {
      const value = query[key]?.trim();
      if (value) params.set(key, value);
    }
    params.set("limit", String(query.limit));
    if (query.cursor) params.set("cursor", query.cursor);
    return adminRequestJson<AuditTimelineResponse>(`/api/v1/admin/audit/events?${params.toString()}`, adminToken);
  },
  selfCheck: (adminToken: string) => adminRequestJson<SelfCheckReport>("/api/v1/admin/operations/self-check", adminToken),
  updatePreflight: (adminToken: string) => adminRequestJson<UpdatePreflightReport>("/api/v1/admin/updates/preflight", adminToken, { cache: "no-store" }),
  sloEvaluations: (adminToken: string) => adminRequestJson<SLOEvaluation[]>("/api/v1/admin/operations/slo-evaluations?limit=200", adminToken),
  evaluateSlos: (adminToken: string) => adminRequestJson<SLOEvaluation[]>("/api/v1/admin/operations/slo-evaluations/run", adminToken, { method: "POST" }),
  operationalAlerts: (adminToken: string) => adminRequestJson<OperationalAlert[]>("/api/v1/admin/operations/alerts?limit=500", adminToken),
  evaluateOperationalAlerts: (adminToken: string) => adminRequestJson<OperationalAlert[]>("/api/v1/admin/operations/alerts/evaluate", adminToken, { method: "POST" }),
  acknowledgeOperationalAlert: (id: string, reason: string, adminToken: string) => adminRequestJson<OperationalAlert>(`/api/v1/admin/operations/alerts/${id}/acknowledge`, adminToken, { method: "POST", body: JSON.stringify({ actor: "operator-ui", reason }) }),
  capacitySnapshots: (adminToken: string) => adminRequestJson<CapacitySnapshot[]>("/api/v1/admin/operations/capacity?limit=500", adminToken),
  activeSchedulerLeases: (
    adminToken: string,
    sortBy: "expires_at" | "created_at" | "priority" = "expires_at",
    order: "asc" | "desc" = "asc",
  ) => adminRequestJson<ActiveSchedulerLeaseInventory>(
    `/api/v1/admin/operations/active-leases?limit=100&sort_by=${sortBy}&order=${order}`,
    adminToken,
    { cache: "no-store" },
  ),
  collectCapacity: (adminToken: string) => adminRequestJson<CapacitySnapshot[]>("/api/v1/admin/operations/capacity/collect", adminToken, { method: "POST" }),
  operationalIncidents: (adminToken: string, limit?: number, offset = 0) => {
    const query = limit === undefined ? "" : `?limit=${limit}&offset=${offset}`;
    return adminRequestJson<OperationalIncident[]>(`/api/v1/admin/operations/incidents${query}`, adminToken);
  },
  recoveryDashboard: (adminToken: string) => adminRequestJson<RecoveryDashboard>("/api/v1/admin/recovery/dashboard", adminToken),
  recoveryPolicies: (adminToken: string) => adminRequestJson<RecoveryPolicy[]>("/api/v1/admin/recovery/policies", adminToken),
  recoveryAssets: (adminToken: string) => adminRequestJson<RecoveryAsset[]>("/api/v1/admin/recovery/assets", adminToken),
  recoveryCapacity: (adminToken: string) => adminRequestJson<BackupCapacityEstimate>("/api/v1/admin/recovery/capacity", adminToken),
  backupSets: (adminToken: string) => adminRequestJson<BackupSet[]>("/api/v1/admin/recovery/backups?limit=200", adminToken),
  createBackupSet: (body: unknown, adminToken: string) => adminRequestJson<BackupSet>("/api/v1/admin/recovery/backups", adminToken, { method: "POST", body: JSON.stringify(body) }),
  verifyBackupSet: (id: string, adminToken: string) => adminRequestJson<BackupSet>(`/api/v1/admin/recovery/backups/${id}/verify`, adminToken, { method: "POST" }),
  restorePlans: (adminToken: string) => adminRequestJson<RestorePlan[]>("/api/v1/admin/recovery/restore-plans?limit=200", adminToken),
  restorePlanPreflight: (id: string, adminToken: string) => adminRequestJson<RestorePlan>(`/api/v1/admin/recovery/restore-plans/${id}/preflight`, adminToken, { method: "POST" }),
  restoreOperations: (adminToken: string) => adminRequestJson<RestoreOperation[]>("/api/v1/admin/recovery/restore-operations?limit=200", adminToken),
  restoreOperationEvents: (id: string, adminToken: string) => adminRequestJson<RestoreOperationEvent[]>(`/api/v1/admin/recovery/restore-operations/${id}/events`, adminToken),
  artifactRecoveries: (adminToken: string) => adminRequestJson<ArtifactRecovery[]>("/api/v1/admin/recovery/artifact-recoveries?limit=200", adminToken),
  recoveryRetentionPreview: (adminToken: string) => adminRequestJson<RecoveryRetentionPreview>("/api/v1/admin/recovery/retention/preview", adminToken),
  applyRecoveryRetention: (adminToken: string) => adminRequestJson<Record<string, number>>("/api/v1/admin/recovery/retention/run", adminToken, { method: "POST" }),
};
