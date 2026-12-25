import { describe, expect, it } from "vitest";
import { gpuEvidence } from "./gpu-evidence";
import type { AcceleratorState, NodeState, SchedulerBudget } from "../types";

const mib = 1024 ** 2;
const at = "2026-12-15T13:40:00Z";
const now = Date.parse(at) + 10_000;
const budget: SchedulerBudget = {
  compute_node_id: "node-1", node_name: "Node", accelerator_id: "gpu-1", accelerator_uuid: "GPU-ax", accelerator_name: "RTX",
  observed_at: at, observation_state: "MEASURED", telemetry_stale_after_seconds: 90,
  total_vram_bytes: 16_000 * mib, observed_used_vram_bytes: 11_000 * mib, observed_free_vram_bytes: 5_000 * mib,
  external_vram_bytes: 4_856 * mib, resident_vram_bytes: 6_144 * mib, leased_vram_bytes: 2_048 * mib, safety_reserve_bytes: 512 * mib,
  schedulable_free_vram_bytes: 2_440 * mib, pressure: false, pressure_state: "NORMAL",
  attribution_confidence: "KNOWN", invariant_delta_bytes: 0, policy_revision: "v1",
};

describe("GPU observation and scheduler evidence", () => {
  it("uses the scheduler's returned estimate without subtracting resident or pending memory again", () => {
    const value = gpuEvidence(budget, now);
    expect(value.measurement).toMatchObject({ used: 11_000 * mib, free: 5_000 * mib, current: true });
    expect(value.plannerFree).toBe(2_440 * mib);
    expect(gpuEvidence({ ...budget, leased_vram_bytes: 0, schedulable_free_vram_bytes: 4_488 * mib }, now).plannerFree).toBe(4_488 * mib);
  });

  it("keeps a true measured zero but hides a legacy compatibility zero and unavailable estimate", () => {
    expect(gpuEvidence({ ...budget, observed_used_vram_bytes: 0 }, now).measurement?.used).toBe(0);
    expect(gpuEvidence({ ...budget, observed_used_vram_bytes: 0, observation_state: undefined }, now)).toMatchObject({ measurement: null, plannerFree: null });
    expect(gpuEvidence({ ...budget, schedulable_free_vram_bytes: 0 }, now).plannerFree).toBe(0);
  });

  it("retains old measured values as historical but withholds a stale/future or failed-read estimate", () => {
    expect(gpuEvidence(budget, now + 90_000)).toMatchObject({ measurement: { current: false, free: 5_000 * mib }, plannerFree: null });
    expect(gpuEvidence(budget, now, undefined, true)).toMatchObject({ measurement: { current: false }, plannerFree: null });
    expect(gpuEvidence({ ...budget, observed_at: "2026-12-15T13:42:00Z" }, now)).toMatchObject({ measurement: null, plannerFree: null });
  });

  it("does not override a fresher device sample with late planner telemetry", () => {
    const hardware = {
      node: { id: "node-1", liveness: "online" } as NodeState,
      accelerator: {
        status: "active", total_vram_bytes: { availability: "known", value: 16_000 * mib },
        telemetry: { observed_at: "2026-12-15T13:40:05Z",
          used_vram_bytes: { availability: "known", value: 12_000 * mib }, free_vram_bytes: { availability: "known", value: 4_000 * mib } },
      } as AcceleratorState,
    };
    expect(gpuEvidence(budget, now, hardware)).toMatchObject({
      measurement: { used: 12_000 * mib, current: true }, plannerFree: null,
    });
    expect(gpuEvidence(budget, now, { ...hardware, node: { ...hardware.node, liveness: "offline" } })).toMatchObject({
      measurement: { used: 12_000 * mib, current: false }, plannerFree: null,
    });
  });
});
