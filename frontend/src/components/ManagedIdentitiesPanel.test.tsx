import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, clearOperatorCredential, hasOperatorCredential, setOperatorCredential } from "../lib/api";
import type { ManagedOperatorCatalog, ManagedOperatorIdentity } from "../types";
import { ManagedIdentitiesPanel } from "./ManagedIdentitiesPanel";
import { ConfigurationWorkspace } from "./ConfigurationWorkspace";

const identity: ManagedOperatorIdentity = {
  source: "managed", subject: "managed:alex", slug: "alex", role: "admin", enabled: true, version: 2,
  created_at: "2026-09-08T08:00:00Z", credentials: [{ id: "cred-1", expires_at: "2027-01-01T00:00:00Z", revoked_at: null, superseded_at: null, last_used_at: null, activated: true, usable: true }],
};
const catalog: ManagedOperatorCatalog = {
  revision: 3, initialized: true, identities: [identity], deployment_identities: [{ source: "deployment", subject: "deployment-admin", role: "admin", credential_id: "external-1", expires_at: "2027-01-01T00:00:00Z" }],
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
function mockApi(initial = catalog, mutation?: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const fetcher = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    if (init.method && init.method !== "GET") return Promise.resolve(mutation?.(url, init) ?? json({ revision: 4, identity, one_time_key: "mfopm_once_secret" }));
    if (url.endsWith("/configuration/settings")) return Promise.resolve(json({ revision: 1, settings: [], read_only: true, environment: "lab" }));
    return Promise.resolve(json(initial));
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}
async function selectIdentity() {
  fireEvent.change(await screen.findByLabelText("Managed identity"), { target: { value: "alex" } });
}
function reason() { fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Approved access maintenance" } }); }
function mutations(fetcher: ReturnType<typeof mockApi>) { return fetcher.mock.calls.filter(([, init]) => init?.method && init.method !== "GET"); }

beforeEach(() => { setOperatorCredential("mfop_test_admin"); });
afterEach(() => { cleanup(); clearOperatorCredential(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("Managed human identity controls", () => {
  it.each(["viewer", "operator"] as const)("preserves %s configuration access without identity management requests", async (role) => {
    const fetcher = mockApi();
    render(<ConfigurationWorkspace role={role} />);
    expect(await screen.findByRole("heading", { name: "Configuration catalog" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Manage operator identities" })).not.toBeInTheDocument();
    expect(fetcher.mock.calls.some(([url]) => String(url).includes("managed-identities"))).toBe(false);
  });

  it("shows admin metadata with read-only deployment sources and quarantined credentials", async () => {
    mockApi({ ...catalog, identities: [{ ...identity, credentials: [{ ...identity.credentials[0], activated: false, usable: false }] }] });
    render(<ManagedIdentitiesPanel role="admin" />);
    await selectIdentity();
    expect(screen.getByText(/Quarantined: administrator recovery rotation required/)).toBeInTheDocument();
    expect(screen.getByText("deployment-admin")).toBeInTheDocument();
    expect(screen.getByText(/Read-only configuration/)).toBeInTheDocument();
    expect(screen.queryByLabelText("One-time operator key")).not.toBeInTheDocument();
  });

  it("issues the first administrator once and hides its memory-only key on the next action", async () => {
    const fetcher = mockApi({ ...catalog, initialized: false, identities: [] });
    const localWrite = vi.spyOn(Storage.prototype, "setItem");
    render(<ManagedIdentitiesPanel role="admin" />);
    fireEvent.change(await screen.findByLabelText("Identity slug"), { target: { value: "alex" } });
    expect(screen.getByLabelText("Identity role")).toBeDisabled();
    reason();
    fireEvent.click(screen.getByRole("button", { name: "Issue one-time key" }));
    expect(await screen.findByDisplayValue("mfopm_once_secret")).toBeInTheDocument();
    const [, init] = mutations(fetcher)[0];
    expect(JSON.parse(String(init?.body))).toMatchObject({ slug: "alex", role: "admin", expected_revision: 3, expires_in_days: 30 });
    expect(localWrite).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Issue new identity" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "Issue new identity" }));
    expect(screen.queryByDisplayValue("mfopm_once_secret")).not.toBeInTheDocument();
    expect(mutations(fetcher)).toHaveLength(1);
  });

  it("rotates with explicit overlap and version, suppresses duplicate submits and clears on navigation", async () => {
    let finish!: (response: Response) => void;
    const fetcher = mockApi(catalog, () => new Promise((resolve) => { finish = resolve; }));
    const view = render(<ManagedIdentitiesPanel role="admin" />);
    await selectIdentity(); fireEvent.click(screen.getByRole("button", { name: "Rotate key" }));
    fireEvent.change(screen.getByLabelText("Previous key overlap (seconds)"), { target: { value: "180" } }); reason();
    const button = screen.getByRole("button", { name: "Rotate and reveal key" });
    fireEvent.click(button); fireEvent.click(button);
    expect(button).toBeDisabled(); expect(mutations(fetcher)).toHaveLength(1);
    expect(JSON.parse(String(mutations(fetcher)[0][1]?.body))).toMatchObject({ expected_version: 2, overlap_seconds: 180 });
    finish(json({ revision: 4, identity, one_time_key: "mfopm_once_secret" }));
    expect(await screen.findByDisplayValue("mfopm_once_secret")).toBeInTheDocument();
    view.unmount();
    render(<ManagedIdentitiesPanel role="admin" />);
    await screen.findByLabelText("Managed identity");
    expect(screen.queryByDisplayValue("mfopm_once_secret")).not.toBeInTheDocument();
  });

  it("requires typed revocation confirmation and sends selected persisted identity version", async () => {
    const fetcher = mockApi(catalog, () => json({ revision: 4, identity }));
    render(<ManagedIdentitiesPanel role="admin" />);
    await selectIdentity(); fireEvent.click(screen.getByRole("button", { name: "Revoke credentials" })); reason();
    fireEvent.click(screen.getByRole("button", { name: "Confirm credential revocation" }));
    expect(mutations(fetcher)).toHaveLength(0);
    fireEvent.change(screen.getByLabelText("Type managed:alex to confirm"), { target: { value: "managed:alex" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm credential revocation" }));
    await screen.findByText("Identity change accepted and audited.");
    expect(JSON.parse(String(mutations(fetcher)[0][1]?.body))).toMatchObject({ expected_version: 2, confirm_subject: "managed:alex" });
  });

  it("shows conflict and forbidden failures without logging out or claiming success", async () => {
    const fetcher = mockApi(catalog, () => json({ error: { code: "IDENTITY_VERSION_CONFLICT", message: "Refresh identity state", correlation_id: "request-42" } }, 409));
    render(<ManagedIdentitiesPanel role="admin" />);
    await selectIdentity(); reason(); fireEvent.click(screen.getByRole("button", { name: "Save access" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("IDENTITY_VERSION_CONFLICT");
    expect(screen.getByRole("alert")).toHaveTextContent("request-42");
    expect(screen.queryByText("Identity change accepted and audited.")).not.toBeInTheDocument();
    expect(hasOperatorCredential()).toBe(true);
    fetcher.mockImplementation(() => Promise.resolve(json({ error: { code: "FORBIDDEN", message: "Administrator required" } }, 403)));
    fireEvent.click(screen.getByRole("button", { name: "Refresh identities" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("FORBIDDEN");
    expect(hasOperatorCredential()).toBe(true);
  });

  it("changes role and enabled state using the selected version", async () => {
    const fetcher = mockApi(catalog, () => json({ revision: 4, identity: { ...identity, enabled: false, role: "viewer", version: 3 } }));
    render(<ManagedIdentitiesPanel role="admin" />);
    await selectIdentity();
    fireEvent.change(screen.getByLabelText("Identity role"), { target: { value: "viewer" } });
    fireEvent.click(screen.getByLabelText("Identity enabled")); reason();
    fireEvent.click(screen.getByRole("button", { name: "Save access" }));
    await screen.findByText("Identity change accepted and audited.");
    expect(JSON.parse(String(mutations(fetcher)[0][1]?.body))).toMatchObject({ expected_version: 2, role: "viewer", enabled: false });
  });

  it("hides an already revealed key when the session locks", async () => {
    mockApi(); render(<ManagedIdentitiesPanel role="admin" />);
    await selectIdentity(); fireEvent.click(screen.getByRole("button", { name: "Rotate key" })); reason();
    fireEvent.click(screen.getByRole("button", { name: "Rotate and reveal key" }));
    await screen.findByDisplayValue("mfopm_once_secret");
    clearOperatorCredential();
    expect(await screen.findByText(/Console session changed/)).toBeInTheDocument();
    expect(screen.queryByDisplayValue("mfopm_once_secret")).not.toBeInTheDocument();
  });

  it("requires safe self-rotation overlap and preserves the replacement through real session polling", async () => {
    let rotated = false;
    let graceExpired = false;
    const fetcher = mockApi(catalog, (_url, init) => {
      expect(JSON.parse(String(init.body)).overlap_seconds).toBeGreaterThanOrEqual(120);
      rotated = true;
      return json({ revision: 4, identity, one_time_key: "mfopm_self_replacement" });
    });
    const original = fetcher.getMockImplementation()!;
    fetcher.mockImplementation((input, init) => {
      if (String(input).endsWith("/identity")) {
        return Promise.resolve(graceExpired
          ? json({ error: { code: "OPERATOR_KEY_INVALID", message: "Previous key expired" } }, 401)
          : json({ subject: "managed:alex", role: "admin" }));
      }
      if (rotated && !init?.method) throw new Error("Issuance must not trigger a metadata refresh");
      return original(input, init);
    });
    render(<ManagedIdentitiesPanel role="admin" currentSubject="managed:alex" />);
    await selectIdentity(); fireEvent.click(screen.getByRole("button", { name: "Rotate key" })); reason();
    const overlap = screen.getByLabelText("Previous key overlap (seconds)");
    fireEvent.change(overlap, { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Rotate and reveal key" }));
    expect(mutations(fetcher)).toHaveLength(0);
    fireEvent.change(overlap, { target: { value: "120" } });
    fireEvent.click(screen.getByRole("button", { name: "Rotate and reveal key" }));
    await screen.findByDisplayValue("mfopm_self_replacement");
    expect(screen.getByRole("button", { name: "Refresh identities" })).toBeDisabled();
    await api.verifyOperatorCredential("");
    expect(hasOperatorCredential()).toBe(true);
    expect(screen.getByDisplayValue("mfopm_self_replacement")).toBeInTheDocument();
    graceExpired = true;
    await expect(api.verifyOperatorCredential("")).rejects.toThrow("Previous key expired");
    expect(hasOperatorCredential()).toBe(false);
    await screen.findByText(/Console session changed/);
    expect(screen.queryByDisplayValue("mfopm_self_replacement")).not.toBeInTheDocument();
  });

  it("checks the live session deadline before self-rotation and accepts a newly unlocked session", async () => {
    setOperatorCredential("mfop_test_admin", Date.now() + 119_000);
    const fetcher = mockApi();
    const view = render(<ManagedIdentitiesPanel role="admin" currentSubject="managed:alex" />);
    await selectIdentity(); fireEvent.click(screen.getByRole("button", { name: "Rotate key" })); reason();
    fireEvent.click(screen.getByRole("button", { name: "Rotate and reveal key" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("120 seconds of verified key and Console session lifetime");
    expect(screen.getByRole("alert")).toHaveTextContent("unlocking cannot extend key expiry");
    expect(mutations(fetcher)).toHaveLength(0);
    view.unmount();
    setOperatorCredential("mfop_fresh_admin", Date.now() + 900_000);
    render(<ManagedIdentitiesPanel role="admin" currentSubject="managed:alex" />);
    await selectIdentity(); fireEvent.click(screen.getByRole("button", { name: "Rotate key" })); reason();
    fireEvent.click(screen.getByRole("button", { name: "Rotate and reveal key" }));
    await screen.findByDisplayValue("mfopm_once_secret");
    expect(mutations(fetcher)).toHaveLength(1);
  });

  it("discards a late issued key after session lock", async () => {
    let finish!: (response: Response) => void;
    mockApi(catalog, () => new Promise((resolve) => { finish = resolve; }));
    render(<ManagedIdentitiesPanel role="admin" />);
    await selectIdentity(); fireEvent.click(screen.getByRole("button", { name: "Rotate key" })); reason();
    fireEvent.click(screen.getByRole("button", { name: "Rotate and reveal key" }));
    clearOperatorCredential();
    finish(json({ revision: 4, identity, one_time_key: "mfopm_late_secret" }));
    expect(await screen.findByText(/Console session changed/)).toBeInTheDocument();
    expect(screen.queryByDisplayValue("mfopm_late_secret")).not.toBeInTheDocument();
  });
});
