import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearOperatorCredential, setOperatorCredential } from "../lib/api";
import { SharedOllamaPanel } from "./SharedOllamaPanel";

const GIB = 1024 ** 3;
const model = (name: string, overrides: Record<string, unknown> = {}) => ({
  name, status: "in_use", purpose: null, consumers: [], stored: true, digest: null,
  size_bytes: 6 * GIB, modified_at: null, family: null, parameter_size: null, quantization: null,
  resident: false, resident_vram_bytes: null, resident_until: null, ...overrides,
});
const node = (overrides: Record<string, unknown> = {}) => ({
  node_id: "node-1", node_name: "GPU Node", observed_at: "2026-11-13T10:00:00Z",
  received_at: "2026-11-13T10:00:01Z", reachable: true, stored_bytes: 0, models: [], ...overrides,
});

function mockEstate(nodes: unknown[] | Error) {
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
    if (!String(input).endsWith("/api/v1/models/shared-ollama")) throw new Error(`Unexpected request ${String(input)}`);
    if (nodes instanceof Error) return Promise.reject(nodes);
    return Promise.resolve(new Response(JSON.stringify({ retention_seconds: 300, nodes }), { status: 200 }));
  }));
}

beforeEach(() => setOperatorCredential("test-operator"));
afterEach(() => { cleanup(); clearOperatorCredential(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe("shared Ollama estate panel", () => {
  it("lists each stored model with its consumers, size and whether it is loaded", async () => {
    mockEstate([node({
      stored_bytes: 19 * GIB,
      models: [
        model("qwen3.5:9b", { consumers: ["geointel", "example-ops"], purpose: "General assistant model", resident: true, quantization: "Q4_K_M" }),
        model("gpt-oss:20b", { status: "unclaimed", size_bytes: 13 * GIB }),
        model("nomic-embed-text:v1.5", { status: "missing", stored: false, size_bytes: null, consumers: ["examplerag"] }),
        model("modelforge-2a654d98:approved", { status: "managed", size_bytes: 3 * GIB }),
      ],
    })]);
    render(<SharedOllamaPanel />);

    const table = await screen.findByRole("table", { name: "Gedeelde Ollama-modellen op GPU Node" });
    const row = (name: string) => within(table).getByRole("row", { name: new RegExp(name.replace(/[.:]/g, "\\$&")) });

    expect(within(row("qwen3.5:9b")).getByText("in gebruik")).toBeInTheDocument();
    expect(within(row("qwen3.5:9b")).getByText("geointel, example-ops")).toBeInTheDocument();
    expect(within(row("qwen3.5:9b")).getByText("6,0 GiB")).toBeInTheDocument();
    expect(within(row("qwen3.5:9b")).getByText("geladen")).toBeInTheDocument();
    expect(within(row("gpt-oss:20b")).getByText("geen gebruiker gemeld")).toBeInTheDocument();
    expect(within(row("nomic-embed-text:v1.5")).getByText("gemeld, niet opgeslagen")).toBeInTheDocument();
    expect(within(row("modelforge-2a654d98:approved")).getByText("via ModelForge")).toBeInTheDocument();
    expect(screen.getByText(/19,0 GiB opgeslagen/)).toBeInTheDocument();
    expect(screen.getByText(/1 zonder gemelde gebruiker \(13,0 GiB\)/)).toBeInTheDocument();
    expect(screen.getByText(/1 gemeld, niet opgeslagen/)).toBeInTheDocument();
  });

  it("says so when the worker has not reported, rather than showing an empty estate", async () => {
    mockEstate([node({ observed_at: null, received_at: null, reachable: null })]);
    render(<SharedOllamaPanel />);

    expect(await screen.findByText(/Geen melding van de runtime-worker op GPU Node in de laatste 5 minuten/)).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("distinguishes an unreachable Ollama from an empty one", async () => {
    mockEstate([node({ reachable: false })]);
    render(<SharedOllamaPanel />);

    expect(await screen.findByText(/De runtime-worker op GPU Node kon Ollama/)).toBeInTheDocument();
  });

  it("reports a failed load without inferring state", async () => {
    mockEstate(new Error("network down"));
    render(<SharedOllamaPanel />);

    expect(await screen.findByRole("alert")).toHaveTextContent("network down");
  });
});
