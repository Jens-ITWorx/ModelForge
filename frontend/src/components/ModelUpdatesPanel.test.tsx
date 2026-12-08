import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearOperatorCredential, setOperatorCredential } from "../lib/api";
import type { ModelSummary } from "../types";
import { ModelUpdatesPanel } from "./ModelUpdatesPanel";

const models = ["a", "b"].map((id) => ({ id, display_name: `Model ${id}`, source_type: "huggingface" } as ModelSummary));
const watch = { id: "watch-1", model_id: "a", upstream_ref: "main", baseline_revision_id: "revision-a", baseline_commit_sha: "a".repeat(40), last_checked_at: null, last_error_code: null, enabled: true, version: 1 };
const notice = { id: "notice-1", watch_id: watch.id, model_id: "a", baseline_commit_sha: watch.baseline_commit_sha, candidate_revision_id: "candidate-1", candidate_commit_sha: "b".repeat(40), status: "new", discovered_at: "2026-09-09T10:00:00Z" };
const response = (value: unknown) => new Response(JSON.stringify(value), { status: 200 });

function mockApi(options: { role?: string; watches?: unknown[]; notices?: unknown[]; checkError?: string; deferredRevision?: Promise<Response>; deferredCreate?: Promise<Response>; trackingConflict?: boolean; monitorEnabled?: boolean } = {}) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/operator/identity")) return Promise.resolve(response({ role: options.role ?? "operator" }));
    if (url.endsWith("/model-updates/monitor")) return Promise.resolve(response({ enabled: options.monitorEnabled ?? false, check_interval_seconds: 86400 }));
    if (url.endsWith("/watches/watch-1") && init?.method === "PATCH") return Promise.resolve(options.trackingConflict
      ? new Response(JSON.stringify({ detail: "model watch changed; refresh before changing tracking" }), { status: 409 })
      : response({ ...watch, ...JSON.parse(String(init.body)), version: 2 }));
    if (url.includes("/models/a/revisions") && options.deferredRevision) return options.deferredRevision;
    if (url.includes("/revisions?")) {
      const id = url.includes("/models/a/") ? "a" : "b";
      return Promise.resolve(response({ items: [
        { id: `revision-${id}`, model_id: id, upstream_revision: "main", resolved_commit_sha: id.repeat(40) },
        { id: `replacement-${id}`, model_id: id, upstream_revision: "candidate", resolved_commit_sha: "c".repeat(40) },
      ] }));
    }
    if (url.endsWith("/watches") && init?.method === "POST") return options.deferredCreate ?? Promise.resolve(response(watch));
    if (url.endsWith("/check")) return Promise.resolve(response({ ...watch, last_error_code: options.checkError ?? null }));
    if (url.endsWith("/dismiss")) return Promise.resolve(response({ ...notice, status: "dismissed" }));
    if (url.includes("/watches?")) return Promise.resolve(response(options.watches ?? []));
    if (url.includes("/notices?")) return Promise.resolve(response(options.notices ?? []));
    throw new Error(`Unexpected request ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function openTracking(): void {
  const details = screen.getByText("Updatecontrole beheren").closest("details")!;
  if (!details.hasAttribute("open")) fireEvent.click(screen.getByText("Updatecontrole beheren"));
}

async function selectBaseline() {
  openTracking();
  await waitFor(() => expect(screen.getByRole("combobox", { name: "Model" })).toBeEnabled());
  fireEvent.change(screen.getByRole("combobox", { name: "Model" }), { target: { value: "a" } });
  await screen.findByRole("option", { name: `main · ${"a".repeat(40)}` });
  fireEvent.change(screen.getByRole("combobox", { name: "Huidige vergelijkingsversie" }), { target: { value: "revision-a" } });
}

beforeEach(() => setOperatorCredential("test-operator"));
afterEach(() => { cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe("eenvoudige modelupdate-inbox", () => {
  it("pauses tracking with an explicit reason and the observed version/baseline", async () => {
    const fetchMock = mockApi({ watches: [watch] });
    render(<ModelUpdatesPanel models={models} />);
    openTracking();
    fireEvent.click(await screen.findByRole("button", { name: "Instellingen wijzigen" }));
    expect(screen.getByRole("button", { name: "Controle pauzeren" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Reden voor wijziging"), { target: { value: "Pause while replacing this model" } });
    fireEvent.click(screen.getByRole("button", { name: "Controle pauzeren" }));
    expect(await screen.findByText("Updatecontrole gepauzeerd.")).toBeInTheDocument();
    const changes = fetchMock.mock.calls.filter(([, init]) => init?.method === "PATCH");
    expect(changes).toHaveLength(1);
    expect(JSON.parse(String(changes[0][1]?.body))).toEqual({
      expected_version: 1, expected_baseline_revision_id: "revision-a", baseline_revision_id: "revision-a",
      enabled: false, reason: "Pause while replacing this model",
    });
  });

  it("requires a separately selected tracking baseline and handles a stale version conflict", async () => {
    const fetchMock = mockApi({ watches: [watch], trackingConflict: true });
    render(<ModelUpdatesPanel models={models} />);
    openTracking();
    fireEvent.click(await screen.findByRole("button", { name: "Instellingen wijzigen" }));
    await screen.findByRole("option", { name: `candidate · ${"c".repeat(40)}` });
    fireEvent.change(screen.getByLabelText("Reden voor wijziging"), { target: { value: "Replacement independently verified" } });
    expect(screen.getByRole("button", { name: "Vergelijkingspunt aanpassen" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Nieuw vergelijkingspunt"), { target: { value: "replacement-a" } });
    fireEvent.click(screen.getByRole("button", { name: "Vergelijkingspunt aanpassen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/model watch changed/);
    expect(screen.queryByText(/Vergelijkingspunt aangepast/)).not.toBeInTheDocument();
    const changes = fetchMock.mock.calls.filter(([, init]) => init?.method === "PATCH");
    expect(JSON.parse(String(changes[0][1]?.body))).toEqual({
      expected_version: 1, expected_baseline_revision_id: "revision-a", baseline_revision_id: "replacement-a",
      enabled: true, reason: "Replacement independently verified",
    });
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("shows automatic monitoring plainly while a paused watch cannot be checked", async () => {
    mockApi({ watches: [{ ...watch, enabled: false }], monitorEnabled: true });
    render(<ModelUpdatesPanel models={models} />);
    expect(await screen.findByText("Automatisch")).toBeInTheDocument();
    expect(screen.getByText(/ongeveer elke 24 uur/)).toBeInTheDocument();
    openTracking();
    expect(screen.getByRole("button", { name: "Nu controleren" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Instellingen wijzigen" }));
    expect(screen.getByRole("button", { name: "Controle hervatten" })).toBeDisabled();
  });

  it("requires an explicit baseline and suppresses duplicate watch creation", async () => {
    let resolve!: (value: Response) => void;
    const fetchMock = mockApi({ deferredCreate: new Promise<Response>((done) => { resolve = done; }) });
    render(<ModelUpdatesPanel models={models} />);
    openTracking();
    expect(screen.getByRole("button", { name: "Updatecontrole opslaan" })).toBeDisabled();
    await selectBaseline();
    fireEvent.change(screen.getByLabelText("Upstream branch/tag om te controleren"), { target: { value: "release" } });
    const form = screen.getByRole("button", { name: "Updatecontrole opslaan" }).closest("form")!;
    fireEvent.submit(form); fireEvent.submit(form);
    const creates = fetchMock.mock.calls.filter(([url, init]) => String(url).endsWith("/watches") && init?.method === "POST");
    expect(creates).toHaveLength(1);
    expect(JSON.parse(String(creates[0][1]?.body))).toEqual({ model_id: "a", upstream_ref: "release", baseline_revision_id: "revision-a" });
    await act(async () => resolve(response(watch)));
    expect(await screen.findByText("Updatecontrole opgeslagen.")).toBeInTheDocument();
  });

  it("does not enable mutations for a viewer, including direct form submission", async () => {
    const fetchMock = mockApi({ role: "viewer", watches: [watch], notices: [notice] });
    render(<ModelUpdatesPanel models={models} />);
    openTracking();
    expect(await screen.findByText(/operator- of beheerderstoegang/)).toBeInTheDocument();
    for (const label of ["Updatecontrole opslaan", "Nu controleren", "Niet tonen"]) expect(screen.getByRole("button", { name: label })).toBeDisabled();
    fireEvent.submit(screen.getByRole("button", { name: "Updatecontrole opslaan" }).closest("form")!);
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("ignores revisions returned for an earlier model selection", async () => {
    let resolve!: (value: Response) => void;
    mockApi({ deferredRevision: new Promise<Response>((done) => { resolve = done; }) });
    render(<ModelUpdatesPanel models={models} />);
    openTracking();
    const picker = screen.getByRole("combobox", { name: "Model" });
    await waitFor(() => expect(picker).toBeEnabled());
    fireEvent.change(picker, { target: { value: "a" } });
    fireEvent.change(picker, { target: { value: "b" } });
    await screen.findByRole("option", { name: `main · ${"b".repeat(40)}` });
    await act(async () => resolve(response({ items: [{ id: "revision-a", model_id: "a", upstream_revision: "main", resolved_commit_sha: "a".repeat(40) }] })));
    expect(screen.queryByRole("option", { name: `main · ${"a".repeat(40)}` })).not.toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Huidige vergelijkingsversie" })).toHaveValue("");
  });

  it("reports a provider failure without claiming a successful check", async () => {
    const failedWatch = { ...watch, last_error_code: "upstream_unavailable" };
    const fetchMock = mockApi({ watches: [failedWatch], checkError: "upstream_unavailable" });
    render(<ModelUpdatesPanel models={models} />);
    openTracking();
    fireEvent.click(await screen.findByRole("button", { name: "Nu controleren" }));
    expect(await screen.findByText("Controle mislukt. Bekijk de fout en probeer later opnieuw.")).toBeInTheDocument();
    expect(screen.getByText(/Laatste controle mislukte: upstream_unavailable/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST").map(([url]) => String(url))).toEqual([expect.stringContaining("/watches/watch-1/check")]);
  });

  it("dismisses only the selected notice and explains that quality is not established", async () => {
    const fetchMock = mockApi({ notices: [notice] });
    render(<ModelUpdatesPanel models={models} />);
    const article = await screen.findByRole("article", { name: "Modelupdate Model a" });
    expect(within(article).getByText(/kwaliteit en geschiktheid moeten nog getest worden/)).toBeInTheDocument();
    fireEvent.click(within(article).getByRole("button", { name: "Niet tonen" }));
    expect(await screen.findByText(/Update uit de inbox verwijderd/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST").map(([url]) => String(url))).toEqual([expect.stringContaining("/notices/notice-1/dismiss")]);
  });

  it("does not apply a mutation result after the operator session changes", async () => {
    let resolve!: (value: Response) => void;
    mockApi({ deferredCreate: new Promise<Response>((done) => { resolve = done; }) });
    render(<ModelUpdatesPanel models={models} />);
    await selectBaseline();
    fireEvent.click(screen.getByRole("button", { name: "Updatecontrole opslaan" }));
    clearOperatorCredential();
    await act(async () => resolve(response(watch)));
    expect(screen.queryByText("Updatecontrole opgeslagen.")).not.toBeInTheDocument();
  });

  it("loads the next notices page with an explicit offset", async () => {
    const fetchMock = mockApi({ notices: Array.from({ length: 100 }, (_, index) => ({ ...notice, id: `notice-${index}` })) });
    render(<ModelUpdatesPanel models={models} />);
    fireEvent.click(await screen.findByRole("button", { name: "Meer updates laden" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/notices?limit=100&offset=100"))).toBe(true));
  });
});
