import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { PublicRelease } from "../lib/api";
import type { BuildStamp } from "../lib/build-identity";
import { BuildIdentitySummary } from "./BuildIdentitySummary";

const web: BuildStamp = {
  version: "1.3.0-rc.1",
  source_commit: "e472d444dd007f22db9f2eac0b97e4e97d0a2993",
  built_at: "2026-09-24T12:00:00Z",
};

const api: PublicRelease = {
  name: "ITWorx ModelForge",
  version: "1.3.0-rc.1",
  release_channel: "rc",
  source_commit: "e472d444dd007f22db9f2eac0b97e4e97d0a2993",
  built_at: "2026-09-24T12:00:00Z",
  image_digest: `sha256:${"f".repeat(64)}`,
  compatibility: {
    schema_revision: "20260924_0038",
    supported_schema_revisions: ["20260924_0038"],
    agent_protocol_version: 1,
    supported_agent_protocol_versions: [1],
    minimum_upgrade_source: "v1.0.0",
    minimum_postgres_major: 16,
  },
};

afterEach(cleanup);

describe("BuildIdentitySummary", () => {
  it("shows release channel, schema revision, and agent protocol from the API", () => {
    render(<BuildIdentitySummary web={web} api={api} />);
    fireEvent.click(screen.getByText("Builds gelijk"));

    expect(screen.getByText("Releasekanaal").parentElement).toHaveTextContent("rc");
    expect(screen.getByText("Schema").parentElement).toHaveTextContent("20260924_0038");
    expect(screen.getByText("Agentprotocol").parentElement).toHaveTextContent("1");
  });

  it("keeps four-image provenance UNKNOWN when the API only reports its own digest", () => {
    render(<BuildIdentitySummary web={web} api={api} />);
    fireEvent.click(screen.getByText("Builds gelijk"));

    const provenance = screen.getByRole("region", { name: "Herkomst van de vier images" });
    expect(within(provenance).getByText("UNKNOWN", { selector: ".status-chip" })).toBeInTheDocument();
    expect(within(provenance).getByText(api.image_digest!)).toBeInTheDocument();
    expect(screen.getByText(/publieke versie-API.*release-manifest.*herkomstbestand/)).toBeInTheDocument();
    expect(screen.getByText("Node Agent-image digest").parentElement).toHaveTextContent("UNKNOWN");
    expect(screen.getByText("Runtime Worker-image digest").parentElement).toHaveTextContent("UNKNOWN");
  });

  it("shows UNKNOWN instead of inferring release metadata when the public API identity is absent", () => {
    render(<BuildIdentitySummary web={web} api={null} />);
    fireEvent.click(screen.getByText("Buildstatus"));

    expect(screen.getByText("Releasekanaal").parentElement).toHaveTextContent("UNKNOWN");
    expect(screen.getByText("API").parentElement?.querySelector("code")).toHaveTextContent("UNKNOWN");
    expect(screen.getByText("Schema").parentElement).toHaveTextContent("UNKNOWN");
    expect(screen.getByText("Agentprotocol").parentElement).toHaveTextContent("UNKNOWN");
    expect(screen.getByText("API-image digest (gerapporteerd)").parentElement).toHaveTextContent("UNKNOWN");
    expect(screen.getByText(/Herkomst van de vier images/)).toBeInTheDocument();
  });
});
