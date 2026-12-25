import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import type { AuditTimelineEvent, AuditTimelineResponse } from "../types";
import { AuditTimelinePanel } from "./AuditTimelinePanel";

const administrator = {
  subject: "admin:ops",
  role: "admin" as const,
  authentication_method: "managed_operator_key",
  credential_id: "audit-admin",
  credential_expires_at: "2026-09-23T10:00:00Z",
  server_time: "2026-09-23T09:00:00Z",
  console_lock_after_seconds: 900,
};

function event(sequence: number, action = "MODEL_UPDATED"): AuditTimelineEvent {
  return {
    id: `00000000-0000-4000-8000-${String(sequence).padStart(12, "0")}`,
    sequence,
    occurred_at: "2026-09-23T08:30:00Z",
    correlation_id: `correlation-${sequence}`,
    actor_type: "operator",
    actor_id: "alice-admin",
    action,
    resource_type: "model",
    resource_id: `model-${sequence}`,
    outcome: "success",
  };
}

function page(events: AuditTimelineEvent[], next_cursor: string | null = null): AuditTimelineResponse {
  return { events, next_cursor, limit: 50 };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("AuditTimelinePanel", () => {
  it("shows typed audit fields, sends bounded filters, and never renders arbitrary details", async () => {
    const unsafeEvent = {
      ...event(2),
      details: { operator_note: "FRONTEND_MUST_NOT_RENDER_SECRET" },
    } as AuditTimelineEvent;
    vi.spyOn(api, "verifyOperatorCredential").mockResolvedValue(administrator);
    vi.spyOn(api, "auditTimeline")
      .mockResolvedValueOnce(page([unsafeEvent], "cursor-next"))
      .mockResolvedValueOnce(page([event(1, "MODEL_CREATED")]));

    render(<AuditTimelinePanel token="admin-session" />);

    expect(await screen.findByText("MODEL_UPDATED")).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /alice-admin/ })).toBeInTheDocument();
    expect(screen.queryByText("FRONTEND_MUST_NOT_RENDER_SECRET")).not.toBeInTheDocument();
    expect(screen.queryByText(/details/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Uitvoerder"), { target: { value: "alice" } });
    fireEvent.change(screen.getByLabelText("Actie"), { target: { value: "updated" } });
    fireEvent.change(screen.getByLabelText("Resource"), { target: { value: "model-2" } });
    fireEvent.change(screen.getByLabelText("Resultaat"), { target: { value: "success" } });
    fireEvent.change(screen.getByLabelText("Correlatie-ID"), { target: { value: "trace-2" } });
    fireEvent.change(screen.getByLabelText("Opgetreden na"), { target: { value: "2026-09-23T08:00" } });
    fireEvent.change(screen.getByLabelText("Opgetreden vóór"), { target: { value: "2026-09-23T09:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Audit-tijdlijn doorzoeken" }));

    await waitFor(() => expect(api.auditTimeline).toHaveBeenCalledTimes(2));
    expect(api.auditTimeline).toHaveBeenLastCalledWith({
      principal: "alice",
      action: "updated",
      resource: "model-2",
      outcome: "success",
      correlation_id: "trace-2",
      occurred_after: new Date("2026-09-23T08:00").toISOString(),
      occurred_before: new Date("2026-09-23T09:00").toISOString(),
      limit: 50,
    }, "admin-session");
  });

  it("loads a cursor page without repeating events", async () => {
    vi.spyOn(api, "verifyOperatorCredential").mockResolvedValue(administrator);
    vi.spyOn(api, "auditTimeline")
      .mockResolvedValueOnce(page([event(2)], "opaque-cursor"))
      .mockResolvedValueOnce(page([event(1, "MODEL_CREATED")]));

    render(<AuditTimelinePanel token="admin-session" />);
    expect(await screen.findByText("MODEL_UPDATED")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Volgende pagina laden" }));

    expect(await screen.findByText("MODEL_CREATED")).toBeInTheDocument();
    expect(api.auditTimeline).toHaveBeenLastCalledWith({ limit: 50, cursor: "opaque-cursor" }, "admin-session");
  });

  it("does not query the timeline for a non-admin role", async () => {
    vi.spyOn(api, "verifyOperatorCredential").mockResolvedValue({ ...administrator, role: "operator" });
    const timeline = vi.spyOn(api, "auditTimeline");

    render(<AuditTimelinePanel token="operator-session" />);

    expect(await screen.findByText("Beheerderstoegang is vereist om auditgebeurtenissen te bekijken.")).toBeInTheDocument();
    expect(timeline).not.toHaveBeenCalled();
  });

  it("shows loading and empty results distinctly", async () => {
    let resolvePage: ((value: AuditTimelineResponse) => void) | undefined;
    vi.spyOn(api, "verifyOperatorCredential").mockResolvedValue(administrator);
    const timeline = vi.spyOn(api, "auditTimeline").mockReturnValue(new Promise((resolve) => { resolvePage = resolve; }));

    render(<AuditTimelinePanel token="admin-session" />);
    await waitFor(() => expect(timeline).toHaveBeenCalledOnce());
    expect(screen.getByText("Auditgebeurtenissen laden…")).toBeInTheDocument();
    resolvePage?.(page([]));
    expect(await screen.findByText("Geen auditgebeurtenissen komen overeen met deze filters.")).toBeInTheDocument();
  });

  it("uses a generic retry message and does not display raw API errors", async () => {
    vi.spyOn(api, "verifyOperatorCredential").mockResolvedValue(administrator);
    vi.spyOn(api, "auditTimeline")
      .mockRejectedValueOnce(new Error("LEAKED_API_SECRET_ERROR"))
      .mockResolvedValueOnce(page([event(1)]));

    render(<AuditTimelinePanel token="admin-session" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Auditgebeurtenissen konden niet worden geladen.");
    expect(screen.queryByText("LEAKED_API_SECRET_ERROR")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Opnieuw proberen" }));
    expect(await screen.findByText("MODEL_UPDATED")).toBeInTheDocument();
  });

  it("requires paired and bounded time filters before querying", async () => {
    vi.spyOn(api, "verifyOperatorCredential").mockResolvedValue(administrator);
    const timeline = vi.spyOn(api, "auditTimeline").mockResolvedValue(page([]));

    render(<AuditTimelinePanel token="admin-session" />);
    await screen.findByText("Geen auditgebeurtenissen komen overeen met deze filters.");
    fireEvent.change(screen.getByLabelText("Opgetreden na"), { target: { value: "2026-09-23T08:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Audit-tijdlijn doorzoeken" }));

    expect(screen.getByRole("alert")).toHaveTextContent("Geef beide tijdsgrenzen op om de audit-tijdlijn te doorzoeken.");
    expect(timeline).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByLabelText("Opgetreden na"), { target: { value: "2024-01-01T00:00" } });
    fireEvent.change(screen.getByLabelText("Opgetreden vóór"), { target: { value: "2025-01-03T00:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Audit-tijdlijn doorzoeken" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Het tijdsbereik mag niet meer dan 366 dagen bedragen.");
    expect(timeline).toHaveBeenCalledTimes(1);
  });
});
