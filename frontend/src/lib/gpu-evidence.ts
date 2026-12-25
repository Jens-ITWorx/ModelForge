import type { AcceleratorState, NodeState, SchedulerBudget } from "../types";

export function gpuBytes(value: number | null | undefined): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

export function formatGpuBytes(value: number | null | undefined, unavailable = "niet beschikbaar"): string {
  const bytes = gpuBytes(value);
  return bytes === null ? unavailable : `${(bytes / 1024 ** 3).toFixed(bytes >= 10 * 1024 ** 3 ? 1 : 2)} GiB`;
}

type Sample = { at: string; time: number; used: number; free: number | null; total: number | null; current: boolean };

function sample(at: string | null | undefined, used: number | null | undefined, free: number | null | undefined, total: number | null | undefined, now: number, maxAgeMs: number, trusted: boolean): Sample | null {
  const time = Date.parse(at ?? "");
  const measured = gpuBytes(used);
  const maximum = gpuBytes(total);
  const available = gpuBytes(free);
  if (!at || !Number.isFinite(time) || time > now || measured === null || (maximum !== null && measured > maximum)) return null;
  return { at, time, used: measured, free: maximum !== null && available !== null && available > maximum ? null : available,
    total: maximum, current: trusted && now - time <= maxAgeMs };
}

export function matchingGpuBudget(node: NodeState, accelerator: AcceleratorState, budgets: SchedulerBudget[]): SchedulerBudget | null {
  const matches = budgets.filter((budget) => budget.accelerator_id === accelerator.id
    && budget.compute_node_id === node.id && Boolean(accelerator.device_uuid)
    && budget.accelerator_uuid === accelerator.device_uuid);
  return matches.length === 1 ? matches[0] : null;
}

export function gpuEvidence(budget: SchedulerBudget | null, now: number, hardware?: { node: NodeState; accelerator: AcceleratorState }, refreshFailed = false) {
  const maxAgeMs = (budget?.telemetry_stale_after_seconds ?? 90) * 1_000;
  const fromBudget = budget && (budget.observation_state === "MEASURED" || budget.observation_state === "STALE")
    ? sample(budget.observed_at, budget.observed_used_vram_bytes, budget.observed_free_vram_bytes,
      budget.total_vram_bytes, now, maxAgeMs, budget.observation_state === "MEASURED" && !refreshFailed)
    : null;
  const accelerator = hardware?.accelerator;
  const telemetry = accelerator?.telemetry;
  const fromNode = sample(telemetry?.observed_at,
    telemetry?.used_vram_bytes?.availability === "known" ? telemetry.used_vram_bytes.value : null,
    telemetry?.free_vram_bytes?.availability === "known" ? telemetry.free_vram_bytes.value : null,
    accelerator?.total_vram_bytes?.availability === "known" ? accelerator.total_vram_bytes.value : null,
    now, maxAgeMs, hardware?.node.liveness === "online" && accelerator?.status === "active");
  const latest = fromNode && (!fromBudget || fromNode.time >= fromBudget.time) ? fromNode : fromBudget;
  const nodeUsable = !hardware || (hardware.node.liveness === "online" && accelerator?.status === "active");
  const measurement = latest && { ...latest, current: latest.current && nodeUsable };
  const plannerCurrent = Boolean(nodeUsable && fromBudget?.current && budget?.attribution_confidence !== "UNKNOWN"
    && (!fromNode || fromNode.time <= fromBudget.time));
  return {
    measurement,
    plannerCurrent,
    plannerFree: plannerCurrent ? gpuBytes(budget?.schedulable_free_vram_bytes) : null,
  };
}
