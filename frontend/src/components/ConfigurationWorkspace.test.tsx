import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ConfigurationWorkspace } from "./ConfigurationWorkspace";

const catalog = {
  environment: "production",
  read_only: true,
  revision: 0,
  overrides: {},
  settings: [
    {
      key: "operator_api_key",
      environment_variable: "MODELFORGE_OPERATOR_API_KEY",
      description: "Operator API key",
      sensitivity: "secret",
      scope: "control_plane",
      required_in_production: true,
      application_mode: "restart_required",
      editable: false,
      configured: true,
      source: "process_environment",
      value: null,
    },
    {
      key: "redis_url",
      environment_variable: "MODELFORGE_REDIS_URL",
      description: "Redis URL",
      sensitivity: "internal",
      scope: "control_plane",
      required_in_production: true,
      application_mode: "restart_required",
      editable: false,
      configured: true,
      source: "dotenv",
      value: "redis://redis.internal:6379/0",
      default_value: "redis://localhost:6379/0",
      validation_rules: {},
    },
    {
      key: "gateway_max_batch_size",
      environment_variable: "MODELFORGE_GATEWAY_MAX_BATCH_SIZE",
      description: "Maximum inputs accepted in a single capability invocation.",
      sensitivity: "public",
      scope: "control_plane",
      required_in_production: false,
      application_mode: "dynamic",
      editable: true,
      configured: true,
      source: "pydantic_default",
      value: 8,
      display_name: "Gateway max batch size",
      category: "gateway",
      data_type: "integer",
      default_value: 8,
      validation_rules: { minimum: 1, maximum: 128 },
      consumer: "control_plane.serving",
      rollback: "Remove the override and apply the reviewed change.",
    },
  ],
};

function stubCatalog() {
  const request = vi.fn(() => Promise.resolve(new Response(JSON.stringify(catalog), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  })));
  vi.stubGlobal("fetch", request);
  return request;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Configuration workspace", () => {
  it("renders secret state without inventing or revealing a secret value", async () => {
    stubCatalog();
    render(<ConfigurationWorkspace />);

    expect(await screen.findByText("operator_api_key")).toBeInTheDocument();
    expect(screen.getByText("Geconfigureerd · waarde verborgen")).toBeInTheDocument();
    expect(screen.queryByText(/do-not-leak/i)).not.toBeInTheDocument();
    expect(screen.getByText("redis://redis.internal:6379/0")).toBeInTheDocument();
    expect(screen.getAllByText("alleen-lezen").length).toBeGreaterThan(0);
  });

  it("shows setting defaults and validation bounds in the catalog", async () => {
    stubCatalog();
    render(<ConfigurationWorkspace />);

    const settingCard = (await screen.findByText("gateway_max_batch_size")).closest("article");
    expect(settingCard).not.toBeNull();
    expect(within(settingCard!).getByText("Standaardwaarde").parentElement).toHaveTextContent("8");
    expect(within(settingCard!).getByText("Validatie").parentElement).toHaveTextContent("Toegestaan: minstens 1 en hoogstens 128.");
    expect(within(settingCard!).getByText("Bron").parentElement).toHaveTextContent("Pydantic-standaardwaarde");
  });

  it("filters by sensitivity and searchable setting metadata", async () => {
    stubCatalog();
    render(<ConfigurationWorkspace />);
    await screen.findByText("operator_api_key");

    fireEvent.change(screen.getByLabelText("Configuratie filteren op gevoeligheid"), { target: { value: "secret" } });
    expect(screen.getByText("operator_api_key")).toBeInTheDocument();
    expect(screen.queryByText("redis_url")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Configuratie filteren op gevoeligheid"), { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Configuratie doorzoeken"), { target: { value: "redis" } });
    expect(screen.getByText("redis_url")).toBeInTheDocument();
    expect(screen.queryByText("operator_api_key")).not.toBeInTheDocument();
  });

  it("refreshes from authoritative API state without write controls", async () => {
    const request = stubCatalog();
    render(<ConfigurationWorkspace />);
    await screen.findByText("operator_api_key");

    fireEvent.click(screen.getByRole("button", { name: "Vernieuwen" }));
    await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("button", { name: /opslaan|toepassen|bewerken/i })).not.toBeInTheDocument();
  });
});
