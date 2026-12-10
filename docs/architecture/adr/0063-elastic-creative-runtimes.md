# ADR 0063: Measured peaks of elastic creative runtimes are telemetry, not a reservation floor

## Status

Proposed on 2026-10-28 for the owner's review. Amends the external creative admission rule of the
`creative.resource@1` control plane (`services/external_creative.py`).

## Context

An external creative allocation reserved `max(requested, measured_peak, configured)` bytes, where
`measured_peak` is the running maximum of every profile observation for that approved resource and is
never reset. For a runtime that holds a fixed working set this is a safe floor: a measured job that
needed more than its configured profile should reserve more next time.

ComfyUI is not such a runtime. It claims whatever VRAM is free, so its observed peak follows the
headroom it was granted rather than what the job needs. PrivateMuse now reports the job delta above
its idle baseline (PrivateMuse PR #179, `c066501f`), but even that delta ends up above what the card can
ever offer. On GPU Node on 2026-10-28 both jobs rendered fine under a 15.03 GB configured grant, then
reported job deltas of 15.33 GB (Hunyuan) and 15.41 GB (LTX). The most the 16 GB card can schedule is
about 15.26 GB (17.17 GB − 1 GiB safety reserve − 0.84 GB observed ComfyUI idle context and driver
reserve). Once a measured peak passes that, every later allocation for the resource queues forever.

## Decision

Elastic creative runtimes are identified per provider by
`MODELFORGE_EXTERNAL_CREATIVE_ELASTIC_PROVIDERS`, a comma-separated list of `provider_resource_id`
values. The default is `configured-comfyui`, the provider id PrivateMuse and the contract tests already
use for ComfyUI. An empty value turns the behaviour off.

For a provider in that list, admission reserves `max(requested, configured)`: the approved configured
profile decides, the measured peak does not. Profile observations are still recorded and the running
maximum is still stored and shown, as telemetry. The decision evidence records
`profile_source: configured_elastic`, `elastic_provider: true` and the stored `measured_peak_vram_bytes`
so an operator can see that the measured peak exceeded the reservation.

All other providers keep the existing rule unchanged.

The flag is a runtime-level setting rather than a resource column on purpose: the live baseline
holds schema `20260909_0032`, and elasticity is a property of the runtime, not of a single model route.

## Consequences

- PrivateMuse's Hunyuan and LTX routes are admitted again at their configured 15.03 GB without a
  manual reset of `measured_peak_vram_bytes`; a reset is optional cleanup only.
- Correctness for elastic runtimes now rests on the configured profile, which the operator approves
  per resource. A configured profile that is too small is no longer corrected by measurement; ComfyUI
  then has less headroom and can run out of memory, as it could before ModelForge coordinated it.
- A requester can still ask for more than the configured profile; `required_vram_bytes` keeps acting
  as a floor.
- Changing the provider list requires an API restart.
