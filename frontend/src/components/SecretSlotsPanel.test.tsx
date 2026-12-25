import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { clearOperatorCredential, setOperatorCredential } from "../lib/api";
import type { SecretSlotCatalog } from "../types";
import { SecretSlotsPanel } from "./SecretSlotsPanel";
const catalog: SecretSlotCatalog = { slot: { slot: "huggingface_control_plane", revision: 4, source: "managed", state: "pending", configured: false, consumer: "huggingface_control_plane_metadata", application_mode: "new_requests", root_key_available: true, candidate_version: 2, active_version: null, node_credentials_managed: false, versions: [{ version: 2, key_id: "external-root", created_at: new Date().toISOString(), revoked_at: null, test_status: "untested", tested_at: null, test_code: null }] }, deployment_secrets: [] };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
function mock(mutation: () => Response | Promise<Response> = () => json({ ...catalog.slot, revision: 5 })) {
  const fetcher = vi.fn((_url: RequestInfo | URL, init?: RequestInit) => Promise.resolve(init?.method === "POST" ? mutation() : json(catalog)));
  vi.stubGlobal("fetch", fetcher); return fetcher;
}
async function ready() { await screen.findByLabelText("Nieuw Hugging Face-token"); fireEvent.change(screen.getByLabelText("Reden voor wijziging van het geheim"), { target: { value: "Rotate provider credential" } }); }
beforeEach(() => setOperatorCredential("mfop_test"));
afterEach(() => { cleanup(); clearOperatorCredential(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
it.each(["viewer", "operator"] as const)("allows %s metadata without mutation controls", async (role) => {
  const fetcher = mock(); render(<SecretSlotsPanel role={role} />);
  expect(await screen.findByText(/Viewer- en operatortoegang is alleen-lezen/)).toBeInTheDocument();
  expect(screen.queryByLabelText("Nieuw Hugging Face-token")).not.toBeInTheDocument(); expect(fetcher).toHaveBeenCalledTimes(1);
});
it("clears the write-only token immediately, sends CAS and never persists it", async () => {
  let finish!: (value: Response) => void; const fetcher = mock(() => new Promise((resolve) => { finish = resolve; }));
  const storage = vi.spyOn(Storage.prototype, "setItem"); render(<SecretSlotsPanel role="admin" />); await ready();
  const input = screen.getByLabelText("Nieuw Hugging Face-token"); expect(input).toHaveAttribute("type", "password");
  fireEvent.change(input, { target: { value: "hf_disposabletest" } }); fireEvent.click(screen.getByText("Kandidaattoken opslaan"));
  expect(input).toHaveValue(""); expect(storage).not.toHaveBeenCalled();
  const body = JSON.parse(String(fetcher.mock.calls[1][1]?.body)); expect(body).toEqual({ expected_revision: 4, reason: "Rotate provider credential", value: "hf_disposabletest" });
  finish(json({ ...catalog.slot, revision: 5 })); expect(await screen.findByText(/Kandidaat opgeslagen/)).toBeInTheDocument();
});
it("shows failed provider tests even with HTTP 200 and leaves activation disabled", async () => {
  mock(() => json({ ...catalog.slot, revision: 5, versions: [{ ...catalog.slot.versions[0], test_status: "failed", tested_at: new Date().toISOString(), test_code: "PROVIDER_REJECTED" }] }));
  render(<SecretSlotsPanel role="admin" />); await ready(); fireEvent.click(screen.getByText("Kandidaat testen"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Providertest mislukt: PROVIDER_REJECTED"); expect(screen.getByText("Kandidaat activeren")).toBeDisabled();
});
it("rejects late mutation results after the session changes and clears input", async () => {
  let finish!: (value: Response) => void; mock(() => new Promise((resolve) => { finish = resolve; }));
  render(<SecretSlotsPanel role="admin" />); await ready(); fireEvent.change(screen.getByLabelText("Nieuw Hugging Face-token"), { target: { value: "hf_disposabletest" } }); fireEvent.click(screen.getByText("Kandidaattoken opslaan"));
  clearOperatorCredential(); finish(json({ ...catalog.slot, revision: 5 }));
  expect(await screen.findByText(/De Consolesessie is gewijzigd/)).toBeInTheDocument(); expect(screen.queryByText(/Kandidaat opgeslagen/)).not.toBeInTheDocument();
});
it("requires typed revocation and reports conflicts without retrying automatically", async () => {
  const fetcher = mock(() => json({ detail: { code: "SECRET_SLOT_CONFLICT", message: "Revision changed" } }, 409));
  render(<SecretSlotsPanel role="admin" />); await ready(); fireEvent.click(screen.getByText("Alle beheerde versies intrekken"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Typ huggingface_control_plane"); expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText("Intrekking van het geheim bevestigen"), { target: { value: "huggingface_control_plane" } }); fireEvent.click(screen.getByText("Alle beheerde versies intrekken"));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Vernieuw de metadata")); expect(fetcher).toHaveBeenCalledTimes(2);
});
it("disables writes without an externally provisioned root key", async () => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(json({ ...catalog, slot: { ...catalog.slot, root_key_available: false } }))));
  render(<SecretSlotsPanel role="admin" />); await screen.findByText(/root-encryptiesleutel moet extern worden ingericht/);
  expect(screen.getByLabelText("Nieuw Hugging Face-token")).toBeDisabled(); expect(screen.getByText("Kandidaattoken opslaan")).toBeDisabled();
});
it("requires a fresh test after the five-minute window", async () => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(json({ ...catalog, slot: { ...catalog.slot, versions: [{ ...catalog.slot.versions[0], test_status: "passed", tested_at: new Date(Date.now() - 301_000).toISOString() }] } }))));
  render(<SecretSlotsPanel role="admin" />); await ready(); expect(screen.getByText("Kandidaat activeren")).toBeDisabled();
});
it("activates the exact recently tested candidate using its current revision", async () => {
  const fetcher = vi.fn((_url: RequestInfo | URL, init?: RequestInit) => Promise.resolve(json(init?.method === "POST" ? { ...catalog.slot, revision: 5, state: "active", active_version: 2 } : { ...catalog, slot: { ...catalog.slot, versions: [{ ...catalog.slot.versions[0], test_status: "passed", tested_at: new Date(Date.now() - 1000).toISOString() }] } })));
  vi.stubGlobal("fetch", fetcher); render(<SecretSlotsPanel role="admin" />); await ready();
  fireEvent.click(screen.getByText("Kandidaat activeren")); expect(await screen.findByText(/Geactiveerd voor nieuwe aanvragen van de ModelForge-server/)).toBeInTheDocument();
  expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body))).toEqual({ expected_revision: 4, reason: "Rotate provider credential", version: 2 });
});
it("clears an unsent token when the session locks", async () => {
  mock(); render(<SecretSlotsPanel role="admin" />); await ready(); const input = screen.getByLabelText("Nieuw Hugging Face-token");
  fireEvent.change(input, { target: { value: "hf_unsentdisposable" } }); clearOperatorCredential();
  await screen.findByText(/De Consolesessie is gewijzigd/); expect(input).toHaveValue("");
});
