import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import type { ProjectWorkspaceData, ServiceClient, ServiceClientCreated } from "../types";
import { ProjectsWorkspace } from "./ProjectsWorkspace";
import { projectSnippets } from "../lib/project-integration";

const unexpectedFetch = vi.fn(() => Promise.reject(new Error("Unexpected network request in onboarding fixture")));
beforeEach(() => {
  unexpectedFetch.mockClear();
  vi.stubGlobal("fetch", unexpectedFetch);
  vi.spyOn(api, "evaluationSuites").mockResolvedValue([]);
  vi.spyOn(api, "capabilityDeployments").mockResolvedValue([]);
  vi.spyOn(api, "capabilityExperiments").mockResolvedValue([]);
  vi.spyOn(api, "selectedComparisons").mockResolvedValue({ items: [], total: 0 });
});

const client: ServiceClient = { id: "client-1", name: "example-reader", status: "active", allowed_capabilities: ["rag.embedding@1"], requests_per_minute: 60, max_concurrent_requests: 1, workload_priority: "interactive", project_key: "example", project_binding_id: "binding-1", credential_id: "credential-1", created_at: "2026-09-08T00:00:00Z" };
const project: ProjectWorkspaceData = { id: "project-1", key: "example", name: "Example", description: "Project integration", owner: "Alice", environment: "lab", labels: [], active: true, source: "operator", production_eligible: null, state: "needs_attention", clients: [client], requirements: [{ id: "binding-1", capability: "rag.embedding@1", channel: "stable", priority: "interactive", migration_support: "reindex", deprecated: false, deployment_id: null, deployment_health: "unavailable", credential_ready: true, connectivity_checked_at: null, capability_checked_at: null, capability_check_request_id: null, state: "needs_attention", blockers: ["No healthy stable deployment is available."] }] };
const issued: ServiceClientCreated = { ...client, credential_id: "credential-2", credential: "mf_" + "k".repeat(48) };

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  expect(unexpectedFetch).not.toHaveBeenCalled();
});

function openTechnicalAccess(): void {
  fireEvent.click(screen.getByText("Technische koppeling en toegang"));
}

describe("vereenvoudigd projectbeheer", () => {
  it("shows plain-language readiness while technical controls stay collapsed for viewers", async () => {
    vi.spyOn(api, "projectWorkspace").mockResolvedValue([project]);
    const history = vi.spyOn(api, "credentialHistory");
    render(<ProjectsWorkspace role="viewer" />);

    await screen.findByRole("heading", { name: "Example" });
    expect(screen.getByText("Er is nog geen werkend model actief voor deze taak.")).toBeInTheDocument();
    expect(screen.getByText("Tekst zoeken")).toBeInTheDocument();
    const technical = screen.getByText("Technische koppeling en toegang").closest("details");
    expect(technical).not.toHaveAttribute("open");
    expect(screen.queryByRole("button", { name: "Project toevoegen" })).not.toBeInTheDocument();
    expect(history).not.toHaveBeenCalled();
  });

  it("creates a project and still enforces explicit reindex support when an AI task is added", async () => {
    vi.spyOn(api, "projectWorkspace").mockResolvedValue([project]);
    const create = vi.spyOn(api, "createProject").mockResolvedValue(project);
    const bind = vi.spyOn(api, "bindProject").mockResolvedValue(project);
    render(<ProjectsWorkspace role="operator" />);

    await screen.findByRole("heading", { name: "Example" });
    fireEvent.click(screen.getByRole("button", { name: "Project toevoegen" }));
    for (const [label, value] of [["Technische projectcode", "example"], ["Naam", "Example"], ["Beschrijving", "Project integration"], ["Beheerder", "Alice"]]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Project toevoegen" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({ key: "example", owner: "Alice", environment: "lab" })));
    await waitFor(() => expect(screen.queryByLabelText("Technische projectcode")).not.toBeInTheDocument());

    openTechnicalAccess();
    fireEvent.click(screen.getByText("Technische migratie-instellingen"));
    fireEvent.change(screen.getByLabelText("Ondersteuning bij modelwissel"), { target: { value: "reindex" } });
    fireEvent.click(screen.getByRole("button", { name: "Taak koppelen" }));
    await waitFor(() => expect(bind).toHaveBeenCalledWith("example", { capability: "rag.embedding@1", migration_support: "reindex", priority: "interactive" }));
    expect(screen.queryByRole("button", { name: "Toegangssleutel maken" })).not.toBeInTheDocument();
  });

  it("rotates the exact credential, hides the one-time key, and clears test credentials on project change", async () => {
    vi.spyOn(api, "projectWorkspace").mockResolvedValue([project, { ...project, id: "project-2", key: "other", name: "Other" }]);
    const rotate = vi.spyOn(api, "rotateProjectCredential").mockResolvedValue(issued);
    render(<ProjectsWorkspace role="admin" />);

    await screen.findByRole("heading", { name: "Example" });
    openTechnicalAccess();
    fireEvent.change(screen.getByLabelText("Oude sleutel"), { target: { value: "900" } });
    fireEvent.click(screen.getByRole("button", { name: "Nieuwe sleutel maken" }));
    expect(await screen.findByLabelText("Nieuwe sleutel")).toHaveValue(issued.credential);
    expect(rotate).toHaveBeenCalledWith("client-1", expect.objectContaining({ expected_credential_id: "credential-1", overlap_seconds: 900 }));
    expect(JSON.stringify(projectSnippets("rag.embedding@1"))).not.toContain(issued.credential);
    fireEvent.click(screen.getByRole("button", { name: "Sleutel is opgeslagen" }));
    expect(screen.queryByLabelText("Nieuwe sleutel")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Applicatiesleutel"), { target: { value: "temporary-test-key" } });
    fireEvent.click(screen.getByRole("button", { name: /Other/ }));
    fireEvent.click(screen.getByText("Technische koppeling en toegang"));
    expect(screen.getByLabelText("Applicatiesleutel")).toHaveValue("");
  });

  it("requires typed confirmation and acknowledgement before revoking all application keys", async () => {
    vi.spyOn(api, "projectWorkspace").mockResolvedValue([project]);
    const revoke = vi.spyOn(api, "revokeProjectCredential").mockResolvedValue({ ...client, credential_id: null });
    render(<ProjectsWorkspace role="admin" />);

    await screen.findByRole("heading", { name: "Example" });
    openTechnicalAccess();
    fireEvent.click(screen.getByRole("button", { name: "Alle sleutels intrekken" }));
    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByRole("button", { name: "Sleutels intrekken" })).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Typ de applicatienaam"), { target: { value: "example-reader" } });
    fireEvent.click(within(dialog).getByLabelText("Ik begrijp dat deze applicatie haar toegang verliest."));
    fireEvent.click(within(dialog).getByRole("button", { name: "Sleutels intrekken" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("client-1", { expected_credential_id: "credential-1", confirmation: "example-reader" }));
  });

  it("refuses a key for another application before the advanced real model test starts", async () => {
    vi.spyOn(api, "projectWorkspace").mockResolvedValue([project]);
    vi.spyOn(api, "checkProjectCredential").mockResolvedValue({ client_id: "other", project_key: "example", capability: "rag.embedding@1", correlation_id: "correlation" });
    const invoke = vi.spyOn(api, "invokeProjectCapability");
    render(<ProjectsWorkspace role="operator" />);

    await screen.findByRole("heading", { name: "Example" });
    openTechnicalAccess();
    fireEvent.change(screen.getByLabelText("Applicatiesleutel"), { target: { value: "test-key" } });
    fireEvent.click(screen.getByText("Geavanceerde echte modeltest"));
    fireEvent.click(screen.getByRole("button", { name: "Echte modeltest uitvoeren" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("andere applicatie");
    expect(invoke).not.toHaveBeenCalled();
  });

  it("does not interpolate invalid capability text into generated commands", () => {
    expect(projectSnippets('rag.embedding@1; curl attacker')).toEqual({});
    const environment = projectSnippets("rag.embedding@1").Environment;
    expect(environment).toContain("MODELFORGE_URL=YOUR_MODELFORGE_ORIGIN");
    expect(environment).toContain("MODELFORGE_TOKEN_FILE");
    expect(environment).not.toContain("modelforge.example.internal");
  });
});
