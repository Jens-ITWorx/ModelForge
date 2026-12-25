import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { api, clearOperatorCredential } from "./lib/api";
import type {
  AcceleratorState, HardwareState, NodeDecommissionPreview, NodeDecommissionResult,
  NodeState, ObservedValue,
} from "./types";

function testIdentity(role: "viewer" | "operator" | "admin" = "admin") {
  return {
    subject: "reviewer",
    role,
    authentication_method: "named_operator_key",
    credential_id: "test-key",
    credential_expires_at: new Date(Date.now() + 3_600_000).toISOString(),
    server_time: new Date().toISOString(),
    console_lock_after_seconds: 900,
  };
}

const known = <T,>(value: T): ObservedValue<T> => ({ value, availability: "known" });
const unknown = <T,>(): ObservedValue<T> => ({ value: null, availability: "unknown", reason: "not reported" });

function accelerator(overrides: Partial<AcceleratorState> = {}): AcceleratorState {
  return {
    id: "accelerator-1",
    node_id: "node-1",
    status: "active",
    device_index: 0,
    device_uuid: "GPU-12345678-1234-1234-1234-123456789abc",
    pci_bus_id: known("0000:01:00.0"),
    name: "NVIDIA Test GPU",
    vendor: "NVIDIA",
    architecture: known("ampere"),
    compute_capability_major: known(8),
    compute_capability_minor: known(6),
    total_vram_bytes: known(8 * 1024 ** 3),
    driver_version: known("581.80"),
    cuda_driver_version: known("13.0"),
    mig_mode_current: known(false),
    first_seen_at: "2026-08-24T00:00:00Z",
    last_seen_at: "2026-08-24T00:00:00Z",
    inventory_at: "2026-08-24T00:00:00Z",
    telemetry: {
      observed_at: "2026-08-24T00:00:00Z",
      used_vram_bytes: known(2 * 1024 ** 3),
      free_vram_bytes: known(6 * 1024 ** 3),
      gpu_utilization_percent: known(25),
      memory_utilization_percent: known(10),
      temperature_c: known(55),
      power_draw_w: known(80),
      power_limit_w: known(200),
      graphics_clock_mhz: known(1500),
      memory_clock_mhz: known(7000),
      fan_speed_percent: unknown(),
      performance_state: known("P2"),
    },
    ...overrides,
  };
}

function node(accelerators: AcceleratorState[] = []): NodeState {
  return {
    id: "node-1",
    generation: 1,
    identity_key: "stable-node-key",
    identity_source: "persisted_uuid",
    hostname: "forge-node",
    display_name: "Forge node",
    status: "active",
    os_name: "Linux",
    os_version: known("test"),
    architecture: "x86_64",
    kernel_version: known("6.6"),
    cpu_model: known("Test CPU"),
    logical_cpu_count: known(16),
    physical_core_count: known(8),
    total_ram_bytes: known(32 * 1024 ** 3),
    available_ram_bytes: known(20 * 1024 ** 3),
    agent_version: "0.1.0",
    first_seen_at: "2026-08-24T00:00:00Z",
    last_seen_at: "2026-08-24T00:00:00Z",
    inventory_at: "2026-08-24T00:00:00Z",
    hardware_fingerprint: "a".repeat(64),
    enabled: true,
    liveness: "online",
    agent_health: "healthy",
    observation_source: "remote_agent",
    protocol_version: 1,
    supported_capabilities: ["hardware.inventory", "hardware.telemetry"],
    last_heartbeat_at: new Date().toISOString(),
    labels: { site: "test" },
    production_eligible: false,
    lab_eligible: true,
    benchmark_eligible: false,
    storage: [],
    accelerators,
  };
}

function hardware(nodes: NodeState[]): HardwareState {
  return {
    overview: {
      status: nodes.length ? "active" : "pending",
      inventory_state: nodes.length ? "active" : "pending",
      node_count: nodes.length,
      accelerator_count: nodes.flatMap((item) => item.accelerators).length,
      last_inventory_at: nodes.length ? "2026-08-24T00:00:00Z" : null,
    },
    nodes,
  };
}

function response(payload: unknown, status = 200): Promise<Response> {
  return Promise.resolve(new Response(JSON.stringify(payload), { status }));
}

function basePayload(url: string, state: HardwareState): unknown {
  if (url.endsWith("/api/v1/system")) return { name: "ModelForge", version: "1.2.3", environment: "test", api_version: "v1", milestone: "project-first", production_inference_available: false };
  if (url.includes("/api/v1/models?")) return { items: [], page: 1, page_size: 20, total: 0, pages: 0 };
  if (url.endsWith("/api/v1/projects")) return [];
  if (url.endsWith("/api/v1/project-integrations")) return [];
  if (url.endsWith("/api/v1/hardware")) return state;
  if (url.endsWith("/api/v1/capability-deployments")) return [];
  if (url.endsWith("/api/v1/scheduler")) return [];
  if (url.endsWith("/api/v1/project-workspace")) return [];
  if (url.includes("/api/v1/project-workspace/changes?")) return { items: [], total: 0 };
  if (url.endsWith("/api/v1/admin/migrations/plans")) return [{
    id: "plan-1", project_id: "project-1", project_binding_id: "binding-1",
    capability_contract_id: "contract-1", migration_class: "REQUIRES_REINDEX", environment: "LAB",
    state: "BACKFILLING", version: 2, generation: 1,
    adapter: { key: "examplerag.qdrant-reindex", version: "1", fingerprint: "a".repeat(64), operations: [] },
    source_identity: {}, target_identity: {}, source_data_target: "source-v1", target_shadow_target: "shadow-v2",
    source_space_ref: "space-v1", target_space_id: "space-v2", corpus_revision: "corpus-v2",
    migration_policy_revision: "policy-v1", validation_policy_revision_id: "validation-v1",
    lifecycle_approval_id: "approval-1", rollback_target_ref: "source-v1", total_expected_items: 10,
    completed_items: 4, failed_items: 0, retryable_items: 0, permanent_failed_items: 0,
    batch_size: 5, priority: "BACKGROUND", rollback_retention_days: 30,
    plan_fingerprint: "b".repeat(64), approval_fingerprint: "c".repeat(64), failure_details: {},
    last_cursor: "4", cancel_requested: false, immutable_at: "2026-09-01T00:00:00Z",
    created_at: "2026-09-01T00:00:00Z", updated_at: "2026-09-01T00:00:00Z",
  }];
  if (url.includes("/api/v1/model-updates/notices")) return [];
  if (url.endsWith("/api/v1/version")) return { name: "ModelForge", version: "1.2.3" };
  if (url.endsWith("/api/v1/health/live")) return { status: "ok", version: "1.2.3" };
  return [];
}

function mockApi(state: HardwareState, role: "viewer" | "operator" | "admin" = "admin"): void {
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/api/v1/operator/identity")) return response(testIdentity(role));
    return response(basePayload(url, state));
  }));
}

async function renderUnlocked(credential = "admin-key"): Promise<void> {
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Inloggen met API-key" }));
  fireEvent.change(await screen.findByLabelText("Operator API-key"), { target: { value: credential } });
  fireEvent.click(screen.getByRole("button", { name: "Aanmelden" }));
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Aanmelden" })).not.toBeInTheDocument());
}

function decommissionPreview(safe: boolean): NodeDecommissionPreview {
  return {
    node_id: "node-1",
    persisted_identity: "stable-node-key",
    hostname: "forge-node",
    display_name: "Forge node",
    current_state: { status: "active", liveness: "offline", enabled: true },
    node_generation: 1,
    dependency_digest: "d".repeat(64),
    safe,
    blockers: safe ? [] : [{ code: "active_serving_job", message: "Queued or running serving jobs must finish first", record_type: "serving_job", count: 1, resource_ids: ["job-1"] }],
    cleanup: [{ record_type: "active_node_credentials", count: 1, action: "revoke" }],
    preserved: [{ record_type: "serving_jobs", count: 3, action: "preserve" }],
    dependent_records: [],
  };
}

function mockDecommission(preview: NodeDecommissionPreview, requests: RequestInit[] = []): void {
  const result: NodeDecommissionResult = {
    operation_id: "operation-1",
    node_id: "node-1",
    persisted_identity: "stable-node-key",
    status: "completed",
    decommissioned_at: "2026-08-28T12:00:00Z",
    cleanup_summary: { active_node_credentials: 1 },
    previous_state: { status: "active" },
    credential_revocations: 1,
    idempotent_replay: false,
  };
  const state = hardware([node()]);
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/api/v1/operator/identity")) return response(testIdentity());
    if (url.endsWith("/decommission/preview")) { requests.push(init ?? {}); return response(preview); }
    if (url.endsWith("/decommission")) { requests.push(init ?? {}); return response(result); }
    return response(basePayload(url, state));
  }));
}

afterEach(() => {
  clearOperatorCredential();
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.location.hash = "";
  window.localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
  document.documentElement.removeAttribute("data-motion");
  document.documentElement.removeAttribute("data-contrast");
});

describe("project-first console shell", () => {
  it("loads only public liveness and version before sign-in", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input); requests.push(url);
      if (url.endsWith("/api/v1/version")) return response({ name: "ModelForge", version: "1.2.3" });
      return response({ status: "healthy", version: "1.2.3" });
    }));
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Aanmelden" })).toBeInTheDocument();
    expect(requests).toHaveLength(2);
    expect(requests.every((url) => url.endsWith("/api/v1/version") || url.endsWith("/api/v1/health/live"))).toBe(true);
  });

  it("keeps build metadata out of the entry screen and states what the console is for", async () => {
    mockApi(hardware([]));
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Aanmelden" })).toBeInTheDocument();
    expect(await screen.findByText("ModelForge-server bereikbaar")).toBeInTheDocument();
    expect(screen.queryByText("Buildstatus")).not.toBeInTheDocument();
    expect(screen.queryByText("Versie")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Elk project op het juiste model" })).toBeInTheDocument();
  });

  it("reports a failed public health check while sign-in remains accessible", async () => {
    mockApi(hardware([]));
    vi.spyOn(api, "liveness").mockRejectedValue(new Error("offline"));
    render(<App />);
    expect(await screen.findByText("ModelForge-server niet bereikbaar")).toHaveAttribute("role", "status");
    expect(screen.getByLabelText("Wachtwoord")).toBeEnabled();
  });

  it("shows API failure without inventing empty inventory or an all-clear", async () => {
    mockApi(hardware([]));
    vi.spyOn(api, "projectWorkspace").mockRejectedValueOnce(new Error("bron onbereikbaar"));
    await renderUnlocked();
    expect(await screen.findByRole("alert")).toHaveTextContent("Projectstatus niet beschikbaar");
    expect(screen.queryByText("Geen openstaande acties")).not.toBeInTheDocument();
    expect(screen.queryByText("Maak je eerste project")).not.toBeInTheDocument();
    expect(screen.getByText(/De keten kan pas getoond worden/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Opnieuw proberen" }));
    expect(await screen.findByRole("button", { name: /Eerste project instellen/ })).toBeInTheDocument();
  });

  it("shows the full registry total and reserves project creation for write roles", async () => {
    mockApi(hardware([]), "viewer");
    vi.spyOn(api, "models").mockResolvedValue({ items: [], total: 32, page: 1, page_size: 20, pages: 2 });
    await renderUnlocked();
    await screen.findByText("Een operator of beheerder kan het eerste project aanmaken.");
    // The registry total lives in the chain detail drawer, which opens on request and closes on Escape.
    expect(screen.queryByRole("button", { name: "32 modellen in register" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByRole("button", { name: "32 modellen in register" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    // The drawer plays a short exit animation before it unmounts.
    await waitFor(() => expect(screen.queryByRole("region", { name: "Ketendetails" })).not.toBeInTheDocument());
    expect(screen.queryByRole("button", { name: /Nieuw project|Eerste project instellen/ })).not.toBeInTheDocument();
  });

  it("offers password sign-in by default and never persists the password", async () => {
    mockApi(hardware([]));
    const login = vi.spyOn(api, "loginWithPassword").mockResolvedValueOnce({ access_token: "mfpw_synthetic", expires_at: new Date(Date.now() + 60_000).toISOString() });
    try {
      render(<App />);
      const input = screen.getByLabelText("Wachtwoord");
      fireEvent.change(input, { target: { value: "synthetic-password" } });
      fireEvent.click(screen.getByRole("button", { name: "Aanmelden" }));
      await screen.findByRole("button", { name: /Vergrendelen/ });
      expect(login).toHaveBeenCalledWith("synthetic-password");
      expect(JSON.stringify(localStorage)).not.toContain("synthetic-password");
      expect(JSON.stringify(sessionStorage)).not.toContain("mfpw_synthetic");
    } finally { login.mockRestore(); }
  });

  it("discards a late password response after switching to API-key mode", async () => {
    mockApi(hardware([]));
    let resolve!: (value: { access_token: string; expires_at: string }) => void;
    const login = vi.spyOn(api, "loginWithPassword").mockImplementationOnce(() => new Promise((done) => { resolve = done; }));
    try {
      render(<App />);
      fireEvent.change(screen.getByLabelText("Wachtwoord"), { target: { value: "synthetic-password" } });
      fireEvent.submit(screen.getByRole("button", { name: "Aanmelden" }).closest("form")!);
      fireEvent.click(screen.getByRole("button", { name: "Inloggen met API-key" }));
      await act(async () => resolve({ access_token: "mfpw_late", expires_at: new Date(Date.now() + 60_000).toISOString() }));
      expect(screen.getByLabelText("Operator API-key")).toHaveValue("");
      expect(screen.queryByRole("button", { name: /Vergrendelen/ })).not.toBeInTheDocument();
    } finally { login.mockRestore(); }
  });

  it("keeps exactly five permanent primary navigation entries", async () => {
    mockApi(hardware([])); await renderUnlocked();
    const navigation = screen.getByRole("navigation", { name: "Beheer" });
    expect(navigation).toBeInTheDocument();
    const buttons = Array.from(navigation.querySelectorAll("button"));
    expect(buttons).toHaveLength(5);
    const labels = buttons.map((button) => button.textContent ?? "").join(" ");
    for (const label of ["Overzicht", "Projecten", "Modellen", "Updates", "Geavanceerd"]) expect(labels).toContain(label);
    expect(screen.queryByRole("navigation", { name: "Geavanceerd" })).not.toBeInTheDocument();
  });

  it("keeps technical modules reachable through the advanced hub", async () => {
    mockApi(hardware([])); await renderUnlocked();
    fireEvent.click(screen.getByRole("button", { name: /Geavanceerd/ }));
    expect(await screen.findByRole("heading", { name: /Uitvoering & capaciteit/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Hardware/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Rollout & rollback/ })).toBeInTheDocument();
  });

  it("shows the first-project onboarding action when there are no projects", async () => {
    mockApi(hardware([])); await renderUnlocked();
    expect(await screen.findByRole("button", { name: /Eerste project instellen/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Eerste project instellen/ }));
    expect(await screen.findByRole("dialog", { name: "Project instellen" })).toBeInTheDocument();
    expect(screen.getByText("1. Projectgegevens")).toBeInTheDocument();
  });

  it("locks and clears the memory-only operator session", async () => {
    mockApi(hardware([])); await renderUnlocked("operator-secret");
    fireEvent.click(await screen.findByRole("button", { name: /Vergrendelen/ }));
    expect(await screen.findByRole("heading", { name: "Aanmelden" })).toBeInTheDocument();
    expect(window.localStorage.getItem("operator-api-key")).toBeNull();
    expect(window.sessionStorage.getItem("operator-api-key")).toBeNull();
  });

  it("persists only the cosmetic theme preference", async () => {
    mockApi(hardware([])); await renderUnlocked();
    const theme = await screen.findAllByRole("button", { name: "Thema wisselen naar licht" });
    fireEvent.click(theme[0]);
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    expect(window.localStorage.getItem("modelforge.theme")).toBe("light");
  });

  it("pauses ambient motion and switches to high contrast on request", async () => {
    mockApi(hardware([])); await renderUnlocked();
    const motion = await screen.findByRole("button", { name: "Beweging pauzeren" });
    expect(document.documentElement).toHaveAttribute("data-motion", "on");
    expect(motion).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(motion);
    expect(document.documentElement).toHaveAttribute("data-motion", "off");
    // One fixed name; the pressed state says whether motion is paused.
    expect(motion).toHaveAttribute("aria-pressed", "true");
    expect(window.localStorage.getItem("modelforge.motion")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: "Hoog contrast" }));
    expect(document.documentElement).toHaveAttribute("data-contrast", "high");
  });

  it("accessibility-gate: opens Quick Jump with the keyboard and restores focus on escape", async () => {
    mockApi(hardware([])); await renderUnlocked();
    const trigger = screen.getByRole("button", { name: /Zoeken/ });
    trigger.focus();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(await screen.findByRole("dialog", { name: "Zoeken in ModelForge" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Zoeken in ModelForge" })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("accessibility-gate: navigates to an advanced route with the keyboard and identifies its active parent", async () => {
    mockApi(hardware([])); await renderUnlocked();
    const trigger = screen.getByRole("button", { name: /Zoeken/ });
    trigger.focus();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });

    const search = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });
    fireEvent.change(search, { target: { value: "Hardware" } });
    fireEvent.keyDown(search, { key: "ArrowDown" });
    fireEvent.keyDown(search, { key: "Enter" });

    expect(await screen.findByRole("heading", { name: "Hardware" })).toBeInTheDocument();
    expect(window.location.hash).toBe("#/advanced/nodes");
    expect(screen.getByRole("button", { name: /Geavanceerd/ })).toHaveAttribute("aria-current", "location");
    expect(trigger).toHaveFocus();
  });

  it("accessibility-gate: announces initial platform loading through a polite status region", async () => {
    let releaseSystem!: (value: Response) => void;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/operator/identity")) return response(testIdentity());
      if (url.endsWith("/api/v1/system")) return new Promise<Response>((resolve) => { releaseSystem = resolve; });
      return response(basePayload(url, hardware([])));
    }));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Inloggen met API-key" }));
    fireEvent.change(await screen.findByLabelText("Operator API-key"), { target: { value: "admin-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Aanmelden" }));
    await waitFor(() => expect(releaseSystem).toBeDefined());

    const loading = screen.getByRole("status");
    expect(loading).toHaveTextContent("ModelForge laden");
    expect(loading).toHaveAttribute("aria-live", "polite");

    await act(async () => { releaseSystem(await response(basePayload("/api/v1/system", hardware([])))); });
    expect(await screen.findByRole("heading", { name: "Overzicht" })).toBeInTheDocument();
  });

  it("accessibility-gate: gives every route control in the top bar an accessible name", async () => {
    mockApi(hardware([])); await renderUnlocked();
    await screen.findByRole("navigation", { name: "Beheer" });

    const routeButtons = within(screen.getByRole("navigation", { name: "Beheer" })).getAllByRole("button");
    expect(routeButtons).toHaveLength(5);
    for (const button of routeButtons) expect(button).toHaveAccessibleName();
    expect(screen.getByRole("button", { name: "Overzicht" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Geavanceerd" })).toBeInTheDocument();
  });

  it("finds advanced functions through Quick Jump without putting them in the primary sidebar", async () => {
    mockApi(hardware([])); await renderUnlocked();
    fireEvent.click(screen.getByRole("button", { name: /Zoeken/ }));
    const search = await screen.findByRole("combobox", { name: "Zoeken in ModelForge" });
    fireEvent.change(search, { target: { value: "Hardware" } });
    fireEvent.click(await screen.findByRole("option", { name: /Hardware/ }));
    expect(await screen.findByRole("heading", { name: "Hardware" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Geavanceerd" })).not.toBeInTheDocument();
  });

  it("opens and closes the mobile navigation without losing the page", async () => {
    mockApi(hardware([])); await renderUnlocked();
    fireEvent.click(await screen.findByRole("button", { name: "Navigatie openen" }));
    const drawer = screen.getByRole("dialog", { name: "Hoofdnavigatie" });
    const close = within(drawer).getByRole("button", { name: "Navigatie sluiten" });
    expect(close).toHaveFocus();
    fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
    const lastRoute = within(drawer).getByRole("button", { name: /Geavanceerd/ });
    expect(lastRoute).toHaveFocus();
    fireEvent.keyDown(lastRoute, { key: "Tab" });
    expect(close).toHaveFocus();
    expect(document.querySelector("#workspace-content")).toHaveAttribute("inert");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.getByRole("button", { name: "Navigatie openen" })).toHaveFocus();
    expect(document.querySelector("#workspace-content")).not.toHaveAttribute("inert");
  });
});

describe("advanced hardware safety", () => {
  it("selects a node from its Quick Jump URL and restores that exact target after refresh", async () => {
    window.location.hash = "#/nodes/node-1";
    mockApi(hardware([node()])); await renderUnlocked();
    expect(await screen.findByRole("heading", { name: "forge-node" })).toBeInTheDocument();
    cleanup();

    await renderUnlocked();
    expect(await screen.findByRole("heading", { name: "forge-node" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "← Alle nodes" }));
    expect(window.location.hash).toBe("#/advanced/nodes");
    expect(await screen.findByRole("heading", { name: "Rekennodes en GPU's" })).toBeInTheDocument();
  });

  it("does not fall back to another node when a Quick Jump ID is absent", async () => {
    window.location.hash = "#/nodes/missing-node";
    mockApi(hardware([node()])); await renderUnlocked();
    expect(await screen.findByRole("status")).toHaveTextContent(/Node missing-node staat niet in de geladen hardware-index/i);
    expect(screen.getByRole("heading", { name: "Rekennodes en GPU's" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "forge-node" })).not.toBeInTheDocument();
  });

  it("renders a no-GPU node without inventing accelerator telemetry", async () => {
    window.location.hash = "#/advanced/nodes";
    mockApi(hardware([node()])); await renderUnlocked();
    fireEvent.click(await screen.findByText("Forge node"));
    expect(await screen.findByText("Geen NVIDIA-accelerator gedetecteerd.")).toBeInTheDocument();
  });

  it("renders measured GPU telemetry when it is reported", async () => {
    window.location.hash = "#/advanced/nodes";
    mockApi(hardware([node([accelerator()])])); await renderUnlocked();
    fireEvent.click(await screen.findByText("Forge node"));
    expect(await screen.findByText("NVIDIA Test GPU")).toBeInTheDocument();
    expect(screen.getByText("25%")).toBeInTheDocument();
    expect(screen.getByText("55 °C")).toBeInTheDocument();
    expect(screen.getByText("80 W")).toBeInTheDocument();
  });

  it("shows fail-closed decommission blockers and no destructive action", async () => {
    window.location.hash = "#/advanced/nodes";
    mockDecommission(decommissionPreview(false)); await renderUnlocked();
    fireEvent.click(await screen.findByText("Forge node"));
    fireEvent.click(screen.getByRole("button", { name: "Impact controleren" }));
    expect(await screen.findByText("1 blokkering(en)")).toBeInTheDocument();
    expect(screen.getByText("Queued or running serving jobs must finish first")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Node definitief decommissionen" })).not.toBeInTheDocument();
  });

  it("requires operator, reason and typed identity before node decommission", async () => {
    window.location.hash = "#/advanced/nodes";
    const requests: RequestInit[] = [];
    mockDecommission(decommissionPreview(true), requests); await renderUnlocked();
    fireEvent.click(await screen.findByText("Forge node"));
    fireEvent.change(screen.getByLabelText("Operatoridentiteit"), { target: { value: "Jens" } });
    fireEvent.change(screen.getByLabelText("Reden"), { target: { value: "Disposable node has left the lab permanently." } });
    fireEvent.click(screen.getByRole("button", { name: "Impact controleren" }));
    expect(await screen.findByText("Veilig om te decommissionen")).toBeInTheDocument();
    const execute = screen.getByRole("button", { name: "Node definitief decommissionen" });
    expect(execute).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Typ stable-node-key/), { target: { value: "stable-node-key" } });
    expect(execute).toBeEnabled();
    fireEvent.click(execute);
    expect(await screen.findByText("Node gedecommissioneerd")).toBeInTheDocument();
    const body = JSON.parse(String(requests.at(-1)?.body));
    expect(body).toMatchObject({ expected_generation: 1, preview_digest: "d".repeat(64), operator: "Jens", confirmation: "stable-node-key" });
  });
});

describe("advanced migration Quick Jump safety", () => {
  it("opens the plans tab and selects the exact migration from its Quick Jump URL", async () => {
    window.location.hash = "#/advanced/migrations?migration=plan-1";
    mockApi(hardware([])); await renderUnlocked();

    expect(await screen.findByText("Snelsprongdoel")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "plannen" })).toHaveAttribute("aria-selected", "true");
  });
});
