import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { clearOperatorCredential, setOperatorCredential } from "../lib/api";
import type { ModelSummary } from "../types";
import { ModelUpdateAttention } from "./ModelUpdateAttention";

beforeEach(() => setOperatorCredential("test-only-operator"));
afterEach(() => { cleanup(); clearOperatorCredential(); vi.unstubAllGlobals(); });

it("shows a candidate notice and opens the inbox without a mutation", async () => {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify([
    { id: "new", model_id: "chosen", status: "new", candidate_commit_sha: "a".repeat(40) },
    { id: "dismissed", model_id: "old", status: "dismissed", candidate_commit_sha: "b".repeat(40) },
  ])));
  vi.stubGlobal("fetch", fetchMock);
  const open = vi.fn();
  render(<ModelUpdateAttention models={[{ id: "chosen", display_name: "Chosen embedding" } as ModelSummary]} onOpen={open} />);
  expect(await screen.findByText(/Chosen embedding/)).toBeInTheDocument();
  expect(screen.queryByText("bbbbbbbbbbbb")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Update-inbox openen" }));
  expect(open).toHaveBeenCalledOnce();
  expect(fetchMock).toHaveBeenCalledOnce();
});

it("does not report an outage as no updates", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("unavailable", { status: 503 })));
  render(<ModelUpdateAttention models={[]} onOpen={() => undefined} />);
  expect(await screen.findByRole("status")).toHaveTextContent(/laden|niet beschikbaar/);
  expect(await screen.findByText(/Update-inbox niet beschikbaar/)).toBeInTheDocument();
  expect(screen.queryByText(/Geen openstaande meldingen/)).not.toBeInTheDocument();
});
