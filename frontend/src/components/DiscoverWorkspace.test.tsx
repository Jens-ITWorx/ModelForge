import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DiscoverWorkspace } from "./DiscoverWorkspace";

const model = {
  id: "11111111-1111-4111-8111-111111111111", key: "qwen", display_name: "Qwen Embedding",
  description: null, source_type: "huggingface", upstream_provider: "Qwen",
  upstream_source: "Qwen/Qwen3-Embedding-0.6B", upstream_metadata: {}, local_metadata: {},
  interpretation_metadata: {}, family: null, modalities: [], parameter_metadata: {},
  license_metadata: { status: "unknown" }, lifecycle: "candidate", revision_count: 0,
  artifact_count: 0, verification_status: "unverified", deployment_status: "not_deployed",
  created_at: "2026-08-25T00:00:00Z", updated_at: "2026-08-25T00:00:00Z",
};
const snapshot = {
  id: "snapshot-1", model_id: model.id, provider: "huggingface", repository_id: model.upstream_source,
  requested_revision: "main", resolved_commit_sha: "a".repeat(40), access_state: "public",
  metadata_snapshot: { pipeline_tag: "feature-extraction" }, card_metadata: { license: "apache-2.0" },
  security_metadata: { evidence_only: true }, source_updated_at: null,
  observed_at: "2026-08-25T00:00:00Z", stale_after: "2026-08-25T01:00:00Z", stale: false,
  files: [{ id: "file-1", path: "model.safetensors", size_bytes: 12, blob_id: "blob", upstream_sha256: "b".repeat(64), file_format: "safetensors", role: "weights", risk_flags: [], metadata_snapshot: {} }],
};
const artifactSet = {
  id: "set-1", revision_id: "revision-1", snapshot_id: snapshot.id,
  variant_key: "safetensors-default", label: "Safetensors Default",
  selection_reason: "Safetensors files were preferred; duplicate pickle weights were excluded.",
  selected_paths: ["model.safetensors"], total_size_bytes: 12, file_count: 1,
  availability: "remote", status: "remote", completeness: "planned", security_status: "unverified",
  license_status: "captured_unreviewed", immutable_at: snapshot.observed_at,
  created_at: snapshot.observed_at, updated_at: snapshot.observed_at,
};

function mockApi(jobs: unknown[] = []): void {
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    let payload: unknown = [];
    if (url.endsWith("/api/v1/operator/identity")) payload = { role: "operator" };
    else if (url.endsWith("/api/v1/model-updates/monitor")) payload = { enabled: false, check_interval_seconds: 86400 };
    else if (url.includes("/api/v1/model-updates/watches?") || url.includes("/api/v1/model-updates/notices?")) payload = [];
    else if (url.includes("/api/v1/models?")) payload = { items: [model], page: 1, page_size: 100, total: 1, pages: 1 };
    else if (url.endsWith("/api/v1/storage-roots")) payload = [{ id: "root-1", compute_node_id: "node-1", name: "GPU Node cache", purpose: "model_artifacts", path: "/host", agent_path: "/data/artifacts/model-registry", status: "ready", writable: true, capacity_bytes: 1000, free_bytes: 800, reserve_bytes: 10, reserve_percent: 10 }];
    else if (url.endsWith("/api/v1/artifact-jobs")) payload = jobs;
    else if (url.endsWith(`/api/v1/models/${model.id}/refresh-upstream`)) payload = snapshot;
    else if (url.includes(`/api/v1/models/${model.id}/revisions`)) payload = { items: [{ id: "revision-1", model_id: model.id, upstream_revision: "main", resolved_commit_sha: "a".repeat(40), metadata_snapshot: {}, discovered_at: snapshot.observed_at, immutable_at: snapshot.observed_at, created_at: snapshot.observed_at, updated_at: snapshot.observed_at }], page: 1, page_size: 100, total: 1, pages: 1 };
    else if (url.endsWith("/api/v1/revisions/revision-1/artifact-sets")) payload = [artifactSet];
    else if (url.endsWith("/api/v1/discovery/search")) payload = [{ repository_id: model.upstream_source, resolved_commit_sha: "a".repeat(40), access_state: "public", pipeline_tag: "feature-extraction", library_name: "transformers", tags: [], downloads: 100, likes: 5, matched_model_id: model.id, upstream_facts: {}, local_interpretation: { approval: "not_evaluated" } }];
    else if (url.endsWith("/api/v1/download-plans") && init?.method === "POST") payload = { id: "plan-1", artifact_set_id: artifactSet.id, compute_node_id: "node-1", storage_root_id: "root-1", repository_id: model.upstream_source, resolved_commit_sha: "a".repeat(40), total_size_bytes: 12, file_count: 1, status: "planned", idempotency_key: "hash", preflight: { trust_remote_code: false }, immutable_payload: {}, planned_at: snapshot.observed_at, expires_at: snapshot.stale_after, immutable_at: snapshot.observed_at, stale: false, files: [{ ordinal: 0, path: "model.safetensors", size_bytes: 12, upstream_sha256: "b".repeat(64), file_format: "safetensors", role: "weights", risk_flags: [] }] };
    else if (url.endsWith("/api/v1/download-plans/plan-1/approve")) payload = { id: "plan-1", artifact_set_id: artifactSet.id, compute_node_id: "node-1", storage_root_id: "root-1", repository_id: model.upstream_source, resolved_commit_sha: "a".repeat(40), total_size_bytes: 12, file_count: 1, status: "ready", idempotency_key: "hash", preflight: { trust_remote_code: false }, immutable_payload: {}, planned_at: snapshot.observed_at, expires_at: snapshot.stale_after, immutable_at: snapshot.observed_at, stale: false, files: [{ ordinal: 0, path: "model.safetensors", size_bytes: 12, upstream_sha256: "b".repeat(64), file_format: "safetensors", role: "weights", risk_flags: [] }] };
    return Promise.resolve(new Response(JSON.stringify(payload), { status: 200 }));
  }));
}

function sourceStep() {
  return screen.getByRole("heading", { name: "Controleer de exacte bron" }).closest("section")!;
}
function downloadStep() {
  return screen.getByRole("heading", { name: "Controleer fit en download voor een test" }).closest("section")!;
}
async function selectModel(id = model.id) {
  const select = within(sourceStep()).getByLabelText("Model");
  await within(select).findByRole("option", { name: "Qwen Embedding" });
  fireEvent.change(select, { target: { value: id } });
}
function revisionInput() {
  return within(sourceStep()).getByLabelText("Branch, tag of exacte commit");
}
function modelVariant() {
  return within(downloadStep()).getByLabelText("Modelvariant");
}
function storageRoot() {
  return within(downloadStep()).getByLabelText("Lokale opslag");
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("begeleide modelzoek- en downloadflow", () => {
  it("rejects empty or whitespace search before sending an upstream request", () => {
    mockApi();
    render(<DiscoverWorkspace />);
    const search = screen.getByRole("button", { name: "Zoeken" });
    expect(search).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Model zoeken"), { target: { value: "   " } });
    fireEvent.submit(search.closest("form")!);
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith("/discovery/search"))).toBe(false);
  });

  it("explains that search and download never change the active model automatically", async () => {
    mockApi();
    render(<DiscoverWorkspace />);
    expect(screen.getByText(/Zoeken of downloaden wijzigt nooit automatisch/)).toBeInTheDocument();
    expect(await screen.findByText("Qwen Embedding", { selector: "option" })).toBeInTheDocument();
  });

  it("shows exact source identity only as technical detail after a successful source check", async () => {
    mockApi();
    render(<DiscoverWorkspace />);
    await selectModel();
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    expect(await screen.findByText("Exacte versie vastgelegd")).toBeInTheDocument();
    expect(screen.getByText("a".repeat(40))).toBeInTheDocument();
    expect(screen.getByText(/Safetensors files were preferred/)).toBeInTheDocument();
  });

  it("shows discovery results as candidates and reuses an already registered model", async () => {
    mockApi();
    render(<DiscoverWorkspace />);
    fireEvent.change(screen.getByLabelText("Model zoeken"), { target: { value: "safe model" } });
    fireEvent.click(screen.getByRole("button", { name: "Zoeken" }));
    expect(await screen.findByText("Qwen3-Embedding-0.6B")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Verder met dit model/ })).toBeInTheDocument();
    expect(screen.getByText(model.upstream_source)).toBeInTheDocument();
  });

  it("reviews and approves an immutable download before execution", async () => {
    mockApi();
    render(<DiscoverWorkspace />);
    await selectModel();
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    fireEvent.click(await screen.findByRole("button", { name: /Download voorbereiden/ }));
    expect(await screen.findByText("De exacte download staat klaar voor jouw goedkeuring.")).toBeInTheDocument();
    expect(screen.getByText("model.safetensors")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Download goedkeuren" }));
    expect(await screen.findByRole("button", { name: /Model downloaden/ })).toBeInTheDocument();
  });

  it("shows a real failed download and an explicit retry", async () => {
    mockApi([{
      id: "job-1", plan_id: "plan-1", compute_node_id: "node-1", storage_root_id: "root-1",
      status: "failed", attempt_count: 3, progress_bytes: 6, total_bytes: 12,
      current_file: "model.safetensors", cancel_requested: false,
      quarantine_relative_path: ".quarantine/job-1", promoted_relative_path: null,
      error_code: "download_transport_error", error_message: "temporary network failure",
      result: {}, started_at: snapshot.observed_at, completed_at: snapshot.observed_at,
      created_at: snapshot.observed_at, updated_at: snapshot.observed_at,
    }]);
    render(<DiscoverWorkspace />);
    expect(await screen.findByText("50% · 0.0 KiB / 0.0 KiB")).toBeInTheDocument();
    expect(screen.getByText("temporary network failure")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Opnieuw proberen" })).toBeInTheDocument();
  });
});

const secondModel = { ...model, id: "22222222-2222-4222-8222-222222222222", key: "ocr", display_name: "OCR candidate", upstream_source: "example/ocr" };
const secondSnapshot = { ...snapshot, id: "snapshot-2", model_id: secondModel.id, repository_id: secondModel.upstream_source, resolved_commit_sha: "c".repeat(40) };
const secondSet = { ...artifactSet, id: "set-2", revision_id: "revision-2", snapshot_id: secondSnapshot.id, label: "OCR weights" };
const readyRoot = { id: "root-1", compute_node_id: "node-1", name: "GPU Node cache", purpose: "model_artifacts", path: "/host", agent_path: "/data/artifacts/model-registry", status: "ready", writable: true, capacity_bytes: 1000, free_bytes: 800, reserve_bytes: 10, reserve_percent: 10 };
const planPayload = { id: "plan-1", artifact_set_id: artifactSet.id, compute_node_id: "node-1", storage_root_id: "root-1", repository_id: model.upstream_source, resolved_commit_sha: snapshot.resolved_commit_sha, total_size_bytes: 12, file_count: 1, status: "planned", idempotency_key: "hash", preflight: { trust_remote_code: false }, immutable_payload: {}, planned_at: snapshot.observed_at, expires_at: snapshot.stale_after, immutable_at: snapshot.observed_at, stale: false, files: [{ ordinal: 0, path: "model.safetensors", size_bytes: 12, upstream_sha256: "b".repeat(64), file_format: "safetensors", role: "weights", risk_flags: [] }] };
function json(payload: unknown, status = 200) { return new Response(JSON.stringify(payload), { status }); }
function deferredResponse() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((done) => { resolve = done; });
  return { promise, resolve };
}
function multiModelApi(intercept?: (url: string, init?: RequestInit) => Response | Promise<Response> | undefined) {
  mockApi();
  const original = globalThis.fetch;
  const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const intercepted = intercept?.(url, init);
    if (intercepted) return Promise.resolve(intercepted);
    if (url.includes("/api/v1/models?")) return Promise.resolve(json({ items: [model, secondModel], page: 1, page_size: 100, total: 2, pages: 1 }));
    if (url.endsWith("/api/v1/storage-roots")) return Promise.resolve(json([readyRoot, { ...readyRoot, id: "root-2", compute_node_id: "node-2", name: "Second node cache" }]));
    if (url.endsWith(`/models/${secondModel.id}/refresh-upstream`)) return Promise.resolve(json(secondSnapshot));
    if (url.includes(`/models/${secondModel.id}/revisions`)) return Promise.resolve(json({ items: [{ id: "revision-2", model_id: secondModel.id, resolved_commit_sha: secondSnapshot.resolved_commit_sha }], page: 1, pages: 1, total: 1 }));
    if (url.endsWith("/revisions/revision-2/artifact-sets")) return Promise.resolve(json([secondSet]));
    return original(input, init);
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
async function resolveFirstCandidate() {
  await selectModel();
  fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
  await screen.findByText("Safetensors files were preferred; duplicate pickle weights were excluded.");
}
async function makePlan() {
  await resolveFirstCandidate();
  fireEvent.click(screen.getByRole("button", { name: /Download voorbereiden/ }));
  await screen.findByRole("button", { name: "Download goedkeuren" });
}
function expectCleared() {
  expect(screen.queryByText("Exacte versie vastgelegd")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Download goedkeuren" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Model downloaden/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Download voorbereiden/ })).not.toBeInTheDocument();
  expect(screen.getByText("Kies en controleer eerst een model bij stap 2.")).toBeInTheDocument();
}

describe("download selection continuity", () => {
  it("selects the noticed candidate and clears an old plan without starting acquisition", async () => {
    const notice = {
      id: "update-1", watch_id: "watch-1", model_id: secondModel.id,
      baseline_commit_sha: "b".repeat(40), candidate_revision_id: "revision-2",
      candidate_commit_sha: secondSnapshot.resolved_commit_sha, status: "new", discovered_at: snapshot.observed_at,
    };
    const fetch = multiModelApi((url) => url.includes("/model-updates/notices?") ? json([notice]) : undefined);
    render(<DiscoverWorkspace />);
    await makePlan();
    const mutationsBefore = fetch.mock.calls.filter(([, init]) => init?.method === "POST").length;
    fireEvent.click(await screen.findByRole("button", { name: /Update bekijken/ }));
    expect(within(sourceStep()).getByLabelText("Model")).toHaveValue(secondModel.id);
    expect(revisionInput()).toHaveValue(secondSnapshot.resolved_commit_sha);
    expect(screen.getByText(/Deze kandidaat kwam uit de update-inbox/)).toBeInTheDocument();
    expectCleared();
    expect(fetch.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(mutationsBefore);
  });

  it("ignores a late plan response after reviewing an update candidate", async () => {
    const pending = deferredResponse();
    const fetch = multiModelApi((url, init) => {
      if (url.includes("/model-updates/notices?")) return json([{
        id: "update-1", watch_id: "watch-1", model_id: secondModel.id,
        baseline_commit_sha: "b".repeat(40), candidate_revision_id: "revision-2",
        candidate_commit_sha: secondSnapshot.resolved_commit_sha, status: "new", discovered_at: snapshot.observed_at,
      }]);
      if (url.endsWith("/download-plans") && init?.method === "POST") return pending.promise;
    });
    render(<DiscoverWorkspace />);
    await resolveFirstCandidate();
    fireEvent.click(screen.getByRole("button", { name: /Download voorbereiden/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Update bekijken/ }));
    await act(async () => pending.resolve(json(planPayload)));
    expectCleared();
    expect(revisionInput()).toHaveValue(secondSnapshot.resolved_commit_sha);
    expect(fetch.mock.calls.filter(([url]) => String(url).endsWith(`/models/${secondModel.id}/refresh-upstream`))).toHaveLength(0);
  });

  it("requires an explicit candidate and sends the requested revision", async () => {
    const fetch = multiModelApi();
    render(<DiscoverWorkspace />);
    await screen.findByRole("option", { name: "Qwen Embedding" });
    expect(within(sourceStep()).getByLabelText("Model")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Bron controleren" })).toBeDisabled();
    await selectModel();
    fireEvent.change(revisionInput(), { target: { value: "release-v2" } });
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    await screen.findByText(snapshot.resolved_commit_sha);
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining(`/models/${model.id}/refresh-upstream`), expect.objectContaining({ body: JSON.stringify({ revision: "release-v2" }) }));
    fireEvent.change(revisionInput(), { target: { value: "next" } });
    expectCleared();
  });

  it("clears the first candidate plan when another persisted model is selected", async () => {
    multiModelApi();
    render(<DiscoverWorkspace />);
    await makePlan();
    await selectModel(secondModel.id);
    expectCleared();
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    expect(await screen.findByText(secondSnapshot.resolved_commit_sha)).toBeInTheDocument();
    expect(screen.queryByText(snapshot.resolved_commit_sha)).not.toBeInTheDocument();
  });

  it("clears the plan through a registered search result", async () => {
    multiModelApi((url) => url.endsWith("/discovery/search") ? json([{ repository_id: secondModel.upstream_source, matched_model_id: secondModel.id, tags: [], access_state: "public" }]) : undefined);
    render(<DiscoverWorkspace />);
    await makePlan();
    fireEvent.change(screen.getByLabelText("Model zoeken"), { target: { value: "safe model" } });
    fireEvent.click(screen.getByRole("button", { name: "Zoeken" }));
    fireEvent.click(await screen.findByRole("button", { name: /Verder met dit model/ }));
    expect(within(sourceStep()).getByLabelText("Model")).toHaveValue(secondModel.id);
    expectCleared();
  });

  it("clears the plan after registering a different search result", async () => {
    multiModelApi((url, init) => {
      if (url.endsWith("/discovery/search")) return json([{ repository_id: secondModel.upstream_source, matched_model_id: null, tags: [], access_state: "public", upstream_facts: {} }]);
      if (url.endsWith("/models") && init?.method === "POST") return json(secondModel);
    });
    render(<DiscoverWorkspace />);
    await makePlan();
    fireEvent.change(screen.getByLabelText("Model zoeken"), { target: { value: "safe model" } });
    fireEvent.click(screen.getByRole("button", { name: "Zoeken" }));
    fireEvent.click(await screen.findByRole("button", { name: "Toevoegen voor beoordeling" }));
    await waitFor(() => expect(within(sourceStep()).getByLabelText("Model")).toHaveValue(secondModel.id));
    expectCleared();
  });

  it("discards a late source response after the selected candidate changes", async () => {
    const pending = deferredResponse();
    multiModelApi((url) => url.endsWith(`/models/${model.id}/refresh-upstream`) ? pending.promise : undefined);
    render(<DiscoverWorkspace />);
    await selectModel();
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    await selectModel(secondModel.id);
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    await screen.findByText(secondSnapshot.resolved_commit_sha);
    await act(async () => { pending.resolve(json(snapshot)); });
    expect(within(sourceStep()).getByLabelText("Model")).toHaveValue(secondModel.id);
    expect(screen.getByText(secondSnapshot.resolved_commit_sha)).toBeInTheDocument();
    expect(screen.queryByText(snapshot.resolved_commit_sha)).not.toBeInTheDocument();
  });

  it("clears previously resolved artifacts when source refresh fails", async () => {
    let fail = false;
    multiModelApi((url) => fail && url.endsWith(`/models/${model.id}/refresh-upstream`) ? json({ detail: "Upstream unavailable" }, 503) : undefined);
    render(<DiscoverWorkspace />);
    await makePlan();
    fail = true;
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    await screen.findByText("Deze stap kon niet worden uitgevoerd");
    expectCleared();
  });

  it.each(["candidate", "root", "revision", "artifact"])("discards a deferred plan after changing %s", async (selection) => {
    const pending = deferredResponse();
    const fetch = multiModelApi((url, init) => url.endsWith("/download-plans") && init?.method === "POST" ? pending.promise : undefined);
    render(<DiscoverWorkspace />);
    await resolveFirstCandidate();
    fireEvent.click(screen.getByRole("button", { name: /Download voorbereiden/ }));
    expect(fetch.mock.calls.filter(([url, init]) => String(url).endsWith("/download-plans") && init?.method === "POST")).toHaveLength(1);
    if (selection === "candidate") await selectModel(secondModel.id);
    else if (selection === "root") fireEvent.change(storageRoot(), { target: { value: "root-2" } });
    else if (selection === "revision") fireEvent.change(revisionInput(), { target: { value: "other" } });
    else fireEvent.change(modelVariant(), { target: { value: "" } });
    await act(async () => { pending.resolve(json(planPayload)); });
    expect(screen.queryByRole("button", { name: "Download goedkeuren" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Model downloaden/ })).not.toBeInTheDocument();
  });

  it("does not resurrect a deferred approval after a selection change", async () => {
    const pending = deferredResponse();
    const fetch = multiModelApi((url) => url.endsWith("/download-plans/plan-1/approve") ? pending.promise : undefined);
    render(<DiscoverWorkspace />);
    await makePlan();
    fireEvent.click(screen.getByRole("button", { name: "Download goedkeuren" }));
    await selectModel(secondModel.id);
    await act(async () => { pending.resolve(json({ ...planPayload, status: "ready" })); });
    expectCleared();
    expect(fetch.mock.calls.filter(([url]) => String(url).endsWith("/download-plans/plan-1/approve"))).toHaveLength(1);
  });

  it("keeps immutable artifact variants from an older snapshot of the same exact revision", async () => {
    multiModelApi((url) => url.endsWith(`/models/${model.id}/refresh-upstream`) ? json({ ...snapshot, id: "new-observation-same-revision" }) : undefined);
    render(<DiscoverWorkspace />);
    await makePlan();
    expect(screen.getByRole("button", { name: "Download goedkeuren" })).toBeInTheDocument();
  });

  it("rejects artifact variants belonging to a different exact revision", async () => {
    multiModelApi((url) => url.endsWith("/revisions/revision-1/artifact-sets") ? json([{ ...artifactSet, revision_id: "unrelated-revision" }]) : undefined);
    render(<DiscoverWorkspace />);
    await selectModel();
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    await screen.findByText("De beschikbare modelvarianten horen niet bij de vastgelegde versie.");
    expectCleared();
  });

  it.each(["artifact_set_id", "storage_root_id", "compute_node_id", "resolved_commit_sha", "repository_id"])("rejects a plan with a different %s", async (field) => {
    multiModelApi((url, init) => url.endsWith("/download-plans") && init?.method === "POST" ? json({ ...planPayload, [field]: "unrelated" }) : undefined);
    render(<DiscoverWorkspace />);
    await resolveFirstCandidate();
    fireEvent.click(screen.getByRole("button", { name: /Download voorbereiden/ }));
    await screen.findByText("De downloadvoorbereiding past niet bij je huidige keuze. Maak ze opnieuw.");
    expect(screen.queryByRole("button", { name: "Download goedkeuren" })).not.toBeInTheDocument();
  });

  it("rejects an approval response for another immutable plan", async () => {
    multiModelApi((url) => url.endsWith("/download-plans/plan-1/approve") ? json({ ...planPayload, id: "different-plan", status: "ready" }) : undefined);
    render(<DiscoverWorkspace />);
    await makePlan();
    fireEvent.click(screen.getByRole("button", { name: "Download goedkeuren" }));
    await screen.findByText("De goedgekeurde download past niet meer bij de gekozen versie. Maak een nieuwe voorbereiding.");
    expect(screen.queryByRole("button", { name: /Model downloaden/ })).not.toBeInTheDocument();
  });

  it("requires an explicit choice when the exact revision has multiple model variants", async () => {
    multiModelApi((url) => url.endsWith("/revisions/revision-1/artifact-sets") ? json([artifactSet, { ...artifactSet, id: "set-variant", label: "Alternative variant" }]) : undefined);
    render(<DiscoverWorkspace />);
    await selectModel();
    fireEvent.click(screen.getByRole("button", { name: "Bron controleren" }));
    await screen.findByText(snapshot.resolved_commit_sha);
    expect(modelVariant()).toHaveValue("");
    expect(screen.getByRole("button", { name: /Download voorbereiden/ })).toBeDisabled();
    fireEvent.change(modelVariant(), { target: { value: artifactSet.id } });
    expect(screen.getByRole("button", { name: /Download voorbereiden/ })).toBeEnabled();
  });

  it("preserves an accepted download after selection changes without restoring its plan", async () => {
    const pending = deferredResponse();
    let executed = false;
    const fetch = multiModelApi((url) => {
      if (url.endsWith("/download-plans/plan-1/execute")) return pending.promise;
      if (url.endsWith("/artifact-jobs") && executed) return json([{ id: "accepted-job", plan_id: "plan-1", status: "queued", progress_bytes: 0, total_bytes: 12, current_file: "Accepted for original candidate", compute_node_id: "node-1", storage_root_id: "root-1" }]);
    });
    render(<DiscoverWorkspace />);
    await makePlan();
    fireEvent.click(screen.getByRole("button", { name: "Download goedkeuren" }));
    fireEvent.click(await screen.findByRole("button", { name: /Model downloaden/ }));
    await selectModel(secondModel.id);
    executed = true;
    await act(async () => { pending.resolve(json({ id: "accepted-job" })); });
    expect(await screen.findByText("Accepted for original candidate")).toBeInTheDocument();
    expectCleared();
    expect(fetch.mock.calls.filter(([url]) => String(url).endsWith("/download-plans/plan-1/execute"))).toHaveLength(1);
  });
});
