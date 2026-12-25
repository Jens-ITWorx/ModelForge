import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { GpuResidencyCard, gpuSnapshots } from "./GpuResidencyDrawer";
import type { CapabilityDeployment, HardwareState, SchedulerBudget } from "../types";
import type { ProjectWorkspaceView } from "../model-management-types";

const hardware = {
  overview: { status: "active", inventory_state: "active", node_count: 1, accelerator_count: 1 },
  nodes: [{ id: "node-1", display_name: "GPU Node", liveness: "online", accelerators: [{ id: "gpu-1", name: "RTX 4080 SUPER", device_index: 0, device_uuid: "GPU-exact", status: "active", total_vram_bytes: { value: 16 * 1024 ** 3, availability: "known" }, telemetry: { used_vram_bytes: { value: 3 * 1024 ** 3, availability: "known" } } }] }],
} as unknown as HardwareState;

const deployments = [
  { id: "warm-deployment", compute_node_id: "node-1", capability: "rag.embedding", accelerator_id: "gpu-1", residency: { state: "warm", measured_resident_vram_bytes: 1_500_000_000, active_requests: 0, worker_instance_id: "worker-exact" } },
  { id: "cold-deployment", compute_node_id: "node-1", capability: "vision.embedding", accelerator_id: "gpu-1", residency: { state: "cold", measured_resident_vram_bytes: 0, active_requests: 0 } },
] as unknown as CapabilityDeployment[];

const budget = [{ compute_node_id: "node-1", accelerator_uuid: "GPU-exact", accelerator_id: "gpu-1", accelerator_name: "RTX 4080 SUPER", observed_used_vram_bytes: 3 * 1024 ** 3, total_vram_bytes: 16 * 1024 ** 3, resident_vram_bytes: 1_500_000_000, schedulable_free_vram_bytes: 11 * 1024 ** 3, pressure: false, pressure_state: "NORMAL", attribution_confidence: "KNOWN", policy_revision: "policy-1" }] as unknown as SchedulerBudget[];

const projects = [{ id: "project-1", key: "examplerag", name: "ExampleRAG", description: "", requirements: [
  { id: "req-1", capability: "rag.embedding", deployment_id: "warm-deployment", serving_model: { display_name: "Exact embedding model" } },
  { id: "req-2", capability: "vision.embedding", deployment_id: "cold-deployment", serving_model: { display_name: "Cold model must not be claimed loaded" } },
], clients: [] }] as unknown as ProjectWorkspaceView[];

afterEach(cleanup);

describe("GPU residency drawer", () => {
  it("joins a scheduler budget only by the exact accelerator ID", () => {
    expect(gpuSnapshots(hardware, deployments, budget)[0].budget?.accelerator_id).toBe("gpu-1");
    expect(gpuSnapshots(hardware, deployments, [{ ...budget[0], accelerator_id: "other" }])[0].budget).toBeNull();
  });

  it("lists only runtime states reported as loaded and preserves their project model identity", () => {
    render(<GpuResidencyCard hardware={hardware} deployments={deployments} budgets={budget} deploymentsLoaded budgetsLoaded projects={projects} />);
    fireEvent.click(screen.getByRole("button", { name: /RTX 4080 SUPER/ }));
    const drawer = screen.getByRole("dialog");
    expect(drawer).toHaveTextContent("Exact embedding model");
    expect(drawer).not.toHaveTextContent("Cold model must not be claimed loaded");
    expect(drawer).toHaveTextContent("worker-exact");
    expect(drawer).toHaveTextContent("Capaciteitsverdeling");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /RTX 4080 SUPER/ })).toHaveFocus();
  });

  it("keeps unavailable residency and scheduler data separate from known zero", () => {
    render(<GpuResidencyCard hardware={hardware} deployments={deployments} deploymentsLoaded={false} budgets={budget} budgetsLoaded={false} projects={projects} />);
    const gpu = screen.getByRole("button", { name: /RTX 4080 SUPER/ });
    expect(gpu).toHaveTextContent("Runtimegegevens niet beschikbaar");
    fireEvent.click(gpu);
    const drawer = screen.getByRole("dialog");
    expect(drawer).not.toHaveTextContent("worker-exact");
    expect(drawer).not.toHaveTextContent("Softwareboekingen");
    expect(drawer).not.toHaveTextContent("geen geladen runtime");
  });

  it("does not imply availability with no scheduler sample", () => {
    render(<GpuResidencyCard hardware={hardware} deployments={deployments} budgets={[]} deploymentsLoaded budgetsLoaded projects={projects} />);
    const trigger = screen.getByRole("button", { name: /RTX 4080 SUPER/ });
    expect(trigger.querySelector(".healthy")).toBeNull();
    expect(trigger).toHaveTextContent("Planning niet bevestigd");
  });

  it("rejects a budget for a different node or UUID even at the same device index", () => {
    const node = hardware.nodes[0];
    const accelerator = node.accelerators[0];
    const match = { ...budget[0], compute_node_id: node.id, accelerator_uuid: accelerator.device_uuid };
    expect(gpuSnapshots(hardware, deployments, [match])[0].budget).toBe(match);
    expect(gpuSnapshots(hardware, deployments, [{ ...match, compute_node_id: "another-node" }])[0].budget).toBeNull();
    expect(gpuSnapshots(hardware, deployments, [{ ...match, accelerator_uuid: "another-uuid" }])[0].budget).toBeNull();
  });

  it("does not turn a missing sample or an unusable planning zero into measured zero", () => {
    const hw = { ...hardware, nodes: hardware.nodes.map((node) => ({ ...node, accelerators: node.accelerators.map((item) => ({ ...item, telemetry: null })) })) };
    const unobserved = { ...budget[0], compute_node_id: "node-1", accelerator_uuid: "GPU-exact", observed_used_vram_bytes: 0, schedulable_free_vram_bytes: 0, attribution_confidence: "UNKNOWN" as const };
    render(<GpuResidencyCard hardware={hw} deployments={[]} budgets={[unobserved]} deploymentsLoaded budgetsLoaded projects={[]} />);
    fireEvent.click(screen.getByRole("button", { name: /RTX 4080 SUPER/ }));
    const drawer = screen.getByRole("dialog");
    expect(drawer).toHaveTextContent("Planning niet bevestigd");
    expect(drawer).not.toHaveTextContent("0.00 GiB");
  });

  it("uses an explicit empty state when every residency is cold", () => {
    render(<GpuResidencyCard hardware={hardware} deployments={[deployments[1]]} budgets={budget} deploymentsLoaded budgetsLoaded projects={projects} />);
    fireEvent.click(screen.getByRole("button", { name: /RTX 4080 SUPER/ }));
    expect(screen.getByRole("dialog")).toHaveTextContent("ModelForge meldt geen geladen runtime voor deze GPU.");
  });
});
