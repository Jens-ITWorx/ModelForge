import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError, clearOperatorCredential, operatorCredentialReference, setOperatorCredential } from "../lib/api";
import type { UpdatePreflightReport } from "../types";
import { UpdatePreflightPanel } from "./UpdatePreflightPanel";
function report(version: string): UpdatePreflightReport {
  const unknown = { status: "UNKNOWN", reason: "not configured" };
  return {
    status: "OBSERVED", observed_at: "2026-01-01T10:00:00Z",
    current: { version, channel: "stable", schema_revision: "rev", agent_protocol_version: "1" },
    approved: { status: "UNKNOWN", notes: unknown, schema_revision: unknown },
    impact: { schema: unknown, breaking: unknown }, backup: { required: unknown },
    provenance: { current: { status: "UNKNOWN" }, approved: { status: "UNKNOWN" } },
  } as unknown as UpdatePreflightReport;
}
afterEach(() => { cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); });
it("clears existing evidence immediately on lock", async () => {
  vi.spyOn(api, "updatePreflight").mockResolvedValue(report("old-release"));
  const view = render(<UpdatePreflightPanel token="session-a" />);
  expect(await screen.findByText("old-release")).toBeInTheDocument();
  view.rerender(<UpdatePreflightPanel token="" />);
  expect(screen.queryByText("old-release")).not.toBeInTheDocument();
  expect(screen.getByText("Beheerderstoegang vereist")).toBeInTheDocument();
});
it("ignores a late result after replacement with the same credential reference", async () => {
  let finishOld!: (value: UpdatePreflightReport) => void;
  vi.spyOn(api, "updatePreflight").mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve; })).mockResolvedValueOnce(report("new-release"));
  setOperatorCredential("credential-a");
  const view = render(<UpdatePreflightPanel token={operatorCredentialReference()} />);
  setOperatorCredential("credential-b");
  view.rerender(<UpdatePreflightPanel token={operatorCredentialReference()} />);
  expect(await screen.findByText("new-release")).toBeInTheDocument();
  await act(async () => { finishOld(report("old-release")); });
  expect(screen.queryByText("old-release")).not.toBeInTheDocument();
  expect(screen.getByText("new-release")).toBeInTheDocument();
});
it("marks failed refresh data stale and removes it if access is denied", async () => {
  vi.spyOn(api, "updatePreflight").mockResolvedValueOnce(report("current-release")).mockRejectedValueOnce(new Error("offline")).mockRejectedValueOnce(new ApiError("denied", 403));
  render(<UpdatePreflightPanel token="session-a" />);
  expect(await screen.findByText("current-release")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Opnieuw controleren" }));
  expect(await screen.findByText("Verouderd bewijs van de voorcontrole")).toBeInTheDocument();
  expect(screen.queryByText(/^Planstatus:/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Opnieuw controleren" }));
  expect(await screen.findByText(/denied/)).toBeInTheDocument();
  expect(screen.queryByText("current-release")).not.toBeInTheDocument();
});
