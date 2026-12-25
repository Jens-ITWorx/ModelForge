import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CreativeResourcePanel } from "./CreativeResourcePanel";

const uncertain = {
  allocation_id: "e7159d72-9fe8-4f62-87b8-07e84e1f1548",
  project_id: "privatemuse",
  installation_id: "gpu_node",
  request_id: "video-42",
  workload: "video",
  resource_ref: "wan2.2:ti2v-5b@sha256:abc",
  provider_resource_id: "configured-comfyui",
  required_vram_bytes: 12 * 1024 ** 3,
  priority: "production",
  state: "uncertain",
  decision_code: "SUBMISSION_OUTCOME_UNKNOWN",
  required_actions: ["unload_configured_ollama"],
  accelerator_id: "gpu-1",
  acquired_at: "2026-09-09T10:00:00Z",
  heartbeat_at: "2026-09-09T10:01:00Z",
  expires_at: "2026-09-09T10:11:00Z",
  uncertain_at: "2026-09-09T10:02:00Z",
  released_at: null,
} as const;

const speechResource = {
  resource_id: "3f087798-d011-42cb-aefd-77325dd90555",
  project_id: "privatemuse",
  resource_ref: "chatterbox.multilingual-v3@unqualified",
  workload: "speech_generation",
  provider_resource_id: "configured-chatterbox",
  approved: false,
  configured_vram_bytes: 4 * 1024 ** 3,
  measured_peak_vram_bytes: null,
  measurement_count: 0,
  updated_at: "2026-09-09T10:00:00Z",
} as const;

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("CreativeResourcePanel", () => {
  it("shows operational allocation evidence and explicit uncertainty reconciliation", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/reconcile")) return Promise.resolve(new Response(JSON.stringify({ ...uncertain, state: "released", released_at: "2026-09-09T10:05:00Z" }), { status: 200 }));
      if (url.includes("/resources")) return Promise.resolve(new Response(JSON.stringify({ items: [speechResource], total: 1 }), { status: 200 }));
      return Promise.resolve(new Response(JSON.stringify({ items: [uncertain], total: 1 }), { status: 200 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<CreativeResourcePanel token="operator-test" />);
    expect(await screen.findByText("wan2.2:ti2v-5b@sha256:abc")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Vertelstem en dialoog" })).toBeInTheDocument();
    expect(screen.getByText("Nieuwe taken kunnen deze route niet gebruiken.")).toBeInTheDocument();
    expect(screen.getByText("12,00 GiB")).toBeInTheDocument();
    expect(screen.getByText("unload configured ollama")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Blokkade behouden" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/Waargenomen providerstatus voor/), { target: { value: "confirm_released" } });
    fireEvent.change(screen.getByLabelText(/Reden van afstemming voor/), { target: { value: "Checked ComfyUI queue and GPU process ownership" } });
    expect(screen.getByRole("button", { name: "Vrijgave bevestigen" })).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/Ik heb gecontroleerd dat de provider/));
    fireEvent.click(screen.getByRole("button", { name: "Vrijgave bevestigen" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(`/allocations/${uncertain.allocation_id}/reconcile`),
      expect.objectContaining({ method: "POST", body: JSON.stringify({ action: "confirm_released", reason: "Checked ComfyUI queue and GPU process ownership" }) }),
    ));
    expect(await screen.findByText("De allocatie is expliciet als vrijgegeven bevestigd.")).toBeInTheDocument();
  });

  it("keeps last known rows visible when refresh fails", async () => {
    let allocationCalls = 0;
    let resourceCalls = 0;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const isResource = String(input).includes("/resources");
      const call = isResource ? ++resourceCalls : ++allocationCalls;
      return call === 1
        ? Promise.resolve(new Response(JSON.stringify({ items: isResource ? [speechResource] : [uncertain], total: 1 }), { status: 200 }))
        : Promise.resolve(new Response(JSON.stringify({ detail: "telemetry timeout" }), { status: 503 }));
    }));
    render(<CreativeResourcePanel token="operator-test" />);
    expect(await screen.findByText("wan2.2:ti2v-5b@sha256:abc")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Vernieuwen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Laatst bekende gegevens blijven zichtbaar");
    expect(screen.getByText("wan2.2:ti2v-5b@sha256:abc")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Vertelstem en dialoog" })).toBeInTheDocument();
  });
});

function deferredResponse() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((done) => { resolve = done; });
  return { promise, resolve: (items: unknown[]) => resolve(new Response(JSON.stringify({ items, total: items.length }), { status: 200 })) };
}

it("ignores an older filter response after the current filter completes", async () => {
  const old = deferredResponse();
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/resources")) return Promise.resolve(new Response(JSON.stringify({ items: [], total: 0 })));
    if (url.includes("state=queued")) return Promise.resolve(new Response(JSON.stringify({ items: [{ ...uncertain, state: "queued", resource_ref: "current-filter" }], total: 1 })));
    return old.promise;
  }));
  render(<CreativeResourcePanel token="operator-test" />);
  fireEvent.change(screen.getByRole("combobox", { name: "Allocatiestatus" }), { target: { value: "queued" } });
  expect(await screen.findByText("current-filter")).toBeInTheDocument();
  await act(async () => { old.resolve([uncertain]); });
  expect(screen.getByText("current-filter")).toBeInTheDocument();
  expect(screen.queryByText(uncertain.resource_ref)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Blokkade behouden" })).not.toBeInTheDocument();
});

it("clears previous session records and ignores late session responses after lock", async () => {
  const old = deferredResponse();
  let calls = 0;
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
    if (String(input).includes("/resources")) return Promise.resolve(new Response(JSON.stringify({ items: [], total: 0 })));
    calls++;
    return calls === 1 ? Promise.resolve(new Response(JSON.stringify({ items: [uncertain], total: 1 }))) : old.promise;
  }));
  const view = render(<CreativeResourcePanel token="first-session" />);
  expect(await screen.findByText(uncertain.resource_ref)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Vernieuwen" }));
  view.rerender(<CreativeResourcePanel token="" />);
  expect(screen.queryByText(uncertain.resource_ref)).not.toBeInTheDocument();
  await act(async () => { old.resolve([uncertain]); });
  expect(screen.queryByText(uncertain.resource_ref)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Vernieuwen" })).toBeDisabled();
  expect(calls).toBe(2);
});

it("does not refresh or announce an old reconciliation after unmount", async () => {
  const pending = deferredResponse();
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/reconcile")) return pending.promise;
    return Promise.resolve(new Response(JSON.stringify({ items: url.includes("/resources") ? [] : [uncertain], total: 1 })));
  });
  vi.stubGlobal("fetch", fetchMock);
  const view = render(<CreativeResourcePanel token="operator-test" />);
  await screen.findByText(uncertain.resource_ref);
  fireEvent.change(screen.getByLabelText(/Reden van afstemming voor/), { target: { value: "Provider still has uncertain work" } });
  fireEvent.click(screen.getByRole("button", { name: "Blokkade behouden" }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
  view.unmount();
  await act(async () => { pending.resolve([]); });
  expect(fetchMock).toHaveBeenCalledTimes(3);
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("describes an interrupted never-granted request without claiming reserved capacity", async () => {
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => Promise.resolve(new Response(JSON.stringify({
    items: String(input).includes("/resources") ? [] : [{ ...uncertain, accelerator_id: null, acquired_at: null,
      decision_code: "CREATIVE_RESTORE_INTERRUPTED" }], total: 1,
  })))));
  render(<CreativeResourcePanel token="operator-test" />);
  await screen.findByText(uncertain.resource_ref);
  expect(screen.getByText("Gevraagd VRAM")).toBeInTheDocument();
  expect(screen.queryByText("VRAM-reservering")).not.toBeInTheDocument();
  expect(screen.getByText(/Er is geen toekenning geregistreerd/)).toHaveTextContent("is geen reservering en bewijst niet dat de uitvoering is gestart");
  expect(screen.queryByText(/deze capaciteitsblokkade opheft/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "In beoordeling houden" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/Waargenomen providerstatus voor/), { target: { value: "confirm_released" } });
  expect(screen.getByRole("button", { name: "Vrijgave bevestigen" })).toBeDisabled();
  expect(screen.getByLabelText(/Ik heb gecontroleerd dat de provider/)).toBeInTheDocument();
});
