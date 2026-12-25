import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api, clearOperatorCredential, setOperatorCredential } from "../lib/api";
import type { CapabilityDeployment, CapabilityExperiment, EvaluationSuite, ProjectWorkspaceData, SelectedComparison } from "../types";
import { SelectedModelComparisonsPanel } from "./SelectedModelComparisonsPanel";

const project = { id: "project", key: "project", name: "My project", active: true,
  requirements: [{ id: "binding", capability: "rag.embedding@1", channel: "stable", deprecated: false, deployment_id: "stable" }],
  clients: [{ id: "client", name: "Project reader", project_binding_id: "binding", status: "active", allowed_capabilities: ["rag.embedding@1"] }],
} as ProjectWorkspaceData;
const stable = { id: "stable", capability: "rag.embedding", contract_version: 1, production: true, status: "stable" } as CapabilityDeployment;
const route = { id: "route", route_key: "candidate-model", capability: "rag.embedding", contract_version: 1, capability_deployment_id: "candidate", status: "active", purpose: "Chosen replacement", deployment: { production: false, status: "candidate" } } as CapabilityExperiment;
const suite = { id: "suite", project_id: "project", name: "Reviewed project cases", latest_revision_id: "suite-revision", latest_revision: "v1", case_count: 2 } as EvaluationSuite;
const record = { id: "comparison", project_binding_id: "binding", consumer_client_id: "client", status: "running", version: 4, expected_cases: 2, current_completed_cases: 1, candidate_completed_cases: 0, created_at: "2026-09-09T10:00:00Z" } as SelectedComparison;

beforeEach(() => {
  setOperatorCredential("test-comparison-operator");
  vi.spyOn(api, "evaluationSuites").mockResolvedValue([suite, { ...suite, id: "other", project_id: "other", name: "Other project suite" }]);
  vi.spyOn(api, "capabilityDeployments").mockResolvedValue([stable]);
  vi.spyOn(api, "capabilityExperiments").mockResolvedValue([route]);
  vi.spyOn(api, "selectedComparisons").mockResolvedValue({ items: [], total: 0 });
});
afterEach(() => { cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
async function open(role: "viewer" | "operator" = "operator") {
  render(<SelectedModelComparisonsPanel project={project} role={role} />);
  await waitFor(() => expect(screen.queryByText("Keuzes voor de vergelijking laden…")).not.toBeInTheDocument());
  fireEvent.change(screen.getByLabelText("Vergelijkingscapaciteit"), { target: { value: "binding" } });
  await screen.findByText("Geen vergelijkingsintenties voor deze vereiste.");
}
function fill() {
  for (const [label, value] of [["Aangewezen projectconsument", "client"], ["Evaluatieset van het project", "suite-revision"], ["Kandidaat-experiment", "route"], ["Huidige indexverwijzing", "current-index"], ["Kandidaat-indexverwijzing", "candidate-index"], ["Corpus-SHA-256", "a".repeat(64)], ["Retrievalconfiguratie-SHA-256", "b".repeat(64)]]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
}
it("uses named project choices and preserves idempotency across uncertain retries", async () => {
  const create = vi.spyOn(api, "createSelectedComparison").mockRejectedValueOnce(new Error("Network unavailable")).mockResolvedValue(record);
  await open(); fill();
  expect(screen.queryByRole("option", { name: /Other project suite/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Vergelijkingsintentie opslaan" }));
  await screen.findByRole("alert");
  const body = create.mock.calls[0][0];
  expect(body).toMatchObject({ project_binding_id: "binding", consumer_client_id: "client", current_deployment_id: "stable", candidate_deployment_id: "candidate", candidate_route_id: "route", corpus_sha256: "a".repeat(64) });
  fireEvent.click(screen.getByRole("button", { name: "Vergelijkingsintentie opslaan" }));
  await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
  expect(create.mock.calls[1][0].idempotency_key).toBe(body.idempotency_key);
  await screen.findByText(/Vergelijkingsintentie opgeslagen/);
});
it("shows actual progress and distinguishes requested cancellation from acknowledgement", async () => {
  const cancel = vi.spyOn(api, "cancelSelectedComparison").mockResolvedValue({ ...record, status: "cancel_requested" });
  await open();
  vi.mocked(api.selectedComparisons).mockResolvedValue({ items: [record], total: 1 });
  fireEvent.click(screen.getByRole("button", { name: "Vergelijkingen vernieuwen" }));
  await screen.findByText("Huidig: 1/2 cases · Kandidaat: 0/2 cases");
  vi.mocked(api.selectedComparisons).mockResolvedValue({ items: [{ ...record, status: "cancel_requested" }], total: 1 });
  fireEvent.click(screen.getByRole("button", { name: "Annulering aanvragen" }));
  await screen.findByText(/bevestiging van de consument is nog in behandeling/);
  expect(cancel).toHaveBeenCalledWith("comparison", 4);
});
it("renews request identity on edits and works on private HTTP without randomUUID", async () => {
  vi.stubGlobal("crypto", { getRandomValues: crypto.getRandomValues.bind(crypto) });
  const create = vi.spyOn(api, "createSelectedComparison").mockRejectedValue(new Error("Try again"));
  await open(); fill();
  fireEvent.click(screen.getByRole("button", { name: "Vergelijkingsintentie opslaan" }));
  await screen.findByRole("alert");
  const first = create.mock.calls[0][0].idempotency_key;
  expect(first).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  fireEvent.change(screen.getByLabelText("Kandidaat-indexverwijzing"), { target: { value: "different-index" } });
  fireEvent.click(screen.getByRole("button", { name: "Vergelijkingsintentie opslaan" }));
  await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
  expect(create.mock.calls[1][0].idempotency_key).not.toBe(first);
});
it("explains the recorded outcome and critical regressions without claiming promotion", async () => {
  await open("viewer");
  vi.mocked(api.selectedComparisons).mockResolvedValue({ items: [{ ...record, status: "completed", evaluation_summary: {
    comparability: "comparable", eligibility: "not_eligible", metric_deltas: { recall_at_10: 0.1 }, critical_regressions: 1,
  } }], total: 1 });
  fireEvent.click(screen.getByRole("button", { name: "Vergelijkingen vernieuwen" }));
  await screen.findByText("Uitkomst: niet geschikt · vergelijkbaar");
  expect(screen.getByText("Kritieke regressies: 1")).toBeInTheDocument();
  expect(screen.getByText("recall at 10: +0,1000")).toBeInTheDocument();
  expect(screen.getByText("Deze geregistreerde uitkomst vervangt of promoveert het huidige model niet.")).toBeInTheDocument();
});

it("keeps viewers read-only", async () => {
  await open("viewer");
  expect(screen.getByText("Vergelijkingsgeschiedenis (alleen lezen).")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Vergelijkingsintentie opslaan" })).not.toBeInTheDocument();
});
it("discards prior project history responses after a project change", async () => {
  let resolve!: (value: { items: SelectedComparison[]; total: number }) => void;
  vi.mocked(api.selectedComparisons).mockReturnValue(new Promise((done) => { resolve = done; }));
  const view = render(<SelectedModelComparisonsPanel project={project} role="viewer" />);
  fireEvent.change(screen.getByLabelText("Vergelijkingscapaciteit"), { target: { value: "binding" } });
  view.rerender(<SelectedModelComparisonsPanel project={{ ...project, id: "other-project", requirements: [] }} role="viewer" />);
  await act(async () => resolve({ items: [record], total: 1 }));
  expect(screen.queryByText("Huidig: 1/2 cases · Kandidaat: 0/2 cases")).not.toBeInTheDocument();
  expect(screen.getByText(/geen actieve embeddingvereiste/)).toBeInTheDocument();
});
