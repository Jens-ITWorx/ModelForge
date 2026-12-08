import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import type { ModelSummary, Page } from "../types";
import { ModelsRegistry } from "./ModelsRegistry";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.location.hash = "";
});

function mockLibrary(): void {
  vi.spyOn(api, "models").mockResolvedValue({ items: [], page: 1, page_size: 100, total: 0, pages: 0 });
  vi.spyOn(api, "installationRationale").mockResolvedValue([]);
  vi.spyOn(api, "projectWorkspace").mockResolvedValue([]);
  vi.spyOn(api, "modelUpdateNotices").mockResolvedValue([]);
  vi.spyOn(api, "modelChanges").mockResolvedValue({ items: [], total: 0 });
}

function model(id: string, displayName = id): ModelSummary {
  return {
    id,
    key: id,
    display_name: displayName,
    description: null,
    source_type: "custom",
    upstream_provider: "fixture",
    upstream_source: `fixture/${id}`,
    upstream_metadata: {},
    local_metadata: {},
    interpretation_metadata: {},
    family: null,
    modalities: [],
    parameter_metadata: {},
    license_metadata: {},
    lifecycle: "candidate",
    deprecated_at: null,
    revision_count: 0,
    artifact_count: 0,
    verification_status: "unknown",
    deployment_status: "not_deployed",
    created_at: "2026-09-24T00:00:00Z",
    updated_at: "2026-09-24T00:00:00Z",
  };
}

function modelPage(items: ModelSummary[], page: number, total: number): Page<ModelSummary> {
  return { items, page, page_size: 100, total, pages: Math.ceil(total / 100) };
}

describe("project-first model library", () => {
  it("requests models within the API page-size limit", async () => {
    mockLibrary();
    render(<ModelsRegistry />);
    await screen.findByText("Geen modellen in deze weergave");

    expect(api.models).toHaveBeenCalledWith("page=1&page_size=100");
  });

  it("loads later model pages and selects a deep link found on page two", async () => {
    mockLibrary();
    const firstPage = Array.from({ length: 100 }, (_, index) => model(`model-${index}`));
    const linkedModel = model("model-100", "Second page model");
    vi.mocked(api.models).mockImplementation(async (query = "") => query.includes("page=2")
      ? modelPage([linkedModel], 2, 101)
      : modelPage(firstPage, 1, 101));
    window.location.hash = "#/models/model-100";

    render(<ModelsRegistry />);

    expect(await screen.findByRole("heading", { name: "Second page model" })).toBeInTheDocument();
    expect(api.models).toHaveBeenNthCalledWith(1, "page=1&page_size=100");
    expect(api.models).toHaveBeenNthCalledWith(2, "page=2&page_size=100");
  });

  it("shows an error when a later model page cannot be loaded", async () => {
    mockLibrary();
    const firstPage = Array.from({ length: 100 }, (_, index) => model(`model-${index}`));
    vi.mocked(api.models)
      .mockResolvedValueOnce(modelPage(firstPage, 1, 101))
      .mockRejectedValueOnce(new Error("Page two unavailable"));

    render(<ModelsRegistry />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Page two unavailable");
    expect(screen.queryByRole("heading", { name: "model-0" })).not.toBeInTheDocument();
  });

  it("uses saved views for user decisions instead of raw lifecycle enums", async () => {
    mockLibrary();
    render(<ModelsRegistry />);
    expect(await screen.findByText("Geen modellen in deze weergave")).toBeInTheDocument();

    const labels = [
      "Alle modellen", "Productiemodellen", "Updates beschikbaar", "Problemen",
      "Ongebruikte modellen", "Kan worden opgeruimd", "Kandidaten",
    ];
    for (const label of labels) expect(screen.getByRole("tab", { name: new RegExp(label) })).toBeInTheDocument();
    expect(screen.queryByLabelText("Status filter")).not.toBeInTheDocument();
  });

  it("keeps model family grouping enabled by default", async () => {
    mockLibrary();
    render(<ModelsRegistry />);
    await screen.findByText("Geen modellen in deze weergave");
    expect(screen.getByRole("checkbox", { name: "Groepeer families" })).toBeChecked();
  });
});
