# ADR 0062: ModelForge keeps the host's default Ollama model loaded

## Status

Accepted on 2026-10-23 by the owner. Builds on [ADR 0061](0061-single-shared-ollama.md) and amends
the rule in `docs/operations/GPU_SCHEDULER.md` that external Ollama VRAM is never managed.

## Context

Since ADR 0061 the host runs one shared Ollama. The Portfolio assistant calls it directly with its
generation model `gemma4:12b`; that model dropped out 15 minutes after the last question, so the next
visitor waited for a cold load. The owner decided that the shared Ollama has a default model for the
Portfolio function, and that ModelForge regulates what is loaded: when another application needs a
different model the GPU switches, and afterwards it returns to the default model.

## Decision

The runtime worker gets a default-model keeper (`default_model.py`), configured by
`MODELFORGE_RUNTIME_WORKER_OLLAMA_DEFAULT_MODEL` (on GPU Node `gemma4:12b`, context 8192 like Portfolio's
own requests). It runs only while the worker is idle, at most every 30 seconds:

- the default model not resident and the GPU free memory at least its residency plus 2 GiB for two
  consecutive checks: load it with `keep_alive -1`;
- the default model resident and free memory below 1.5 GiB: unload it, so other GPU work (ComfyUI,
  Tdarr, another model) gets the memory;
- before ModelForge loads its own Ollama model (probe or serving load): unload the default model only
  when the expected residency would not fit beside it, and do not reload it during that load;
- the default model resident and the host's available memory (`MemAvailable`) below 8 GiB: unload it,
  so other host workloads (builds, test gates) get the RAM; reload it only once `MemAvailable` minus
  the host RAM the model will take is at least 12 GiB and at least 10 minutes have passed, together
  with the GPU condition above (amendment of 2026-10-24, restore projected since 2026-11-20);
- an external creative allocation waiting for the GPU: unload the default model; while an allocation is
  queued or granted: do not load it (amendment of 2026-11-03).

The keeper only ever loads or unloads the default model, never another application's model, and an
Ollama failure is logged without stopping the worker. Portfolio requests the default model with
`keep_alive -1`, so it no longer expires by itself; unloading it is left to this keeper and to Ollama's
own eviction.

## Consequences

- At rest the default model is loaded, so Portfolio answers without a cold start.
- Yielding is reactive: a GPU workload that allocates faster than one check interval can still find
  the memory taken briefly. ModelForge's own loads make room before they start.
- With the default model resident, ModelForge's schedulable VRAM is smaller; its scheduler already
  treats external Ollama usage as observed pressure.
- A changed worker image requires a new RuntimeEnvironment and requalification of `assistant.ops`.

## Amendment 2026-10-24: host memory

A resident default model also holds host RAM. On GPU Node a Wilms test gate stopped on host memory while
`gemma4:12b` was resident, and the GPU Node coordinator unloaded the model by hand; the keeper reloaded it
within a minute, because it only watched GPU memory. The owner chose to let the keeper also yield to host
memory pressure instead of giving up the resident default model. The keeper reads the host's
`MemAvailable` from `/proc/meminfo` (a container reports the host's memory): below
`MODELFORGE_RUNTIME_WORKER_OLLAMA_DEFAULT_YIELD_HOST_AVAILABLE_BYTES` (default 8 GiB) it unloads the
default model, and it reloads it only at or above
`MODELFORGE_RUNTIME_WORKER_OLLAMA_DEFAULT_RESTORE_HOST_AVAILABLE_BYTES` (default 12 GiB, the owner's
choice) for the usual consecutive checks, and no sooner than
`MODELFORGE_RUNTIME_WORKER_OLLAMA_DEFAULT_HOST_YIELD_HOLD_SECONDS` (default 600) after a host-memory
yield. Since 2026-11-20 the restore compares `MemAvailable` minus the model's own host RAM with that
threshold, so both thresholds describe the same loaded state: `gemma4:12b` holds about 8.5 GiB of
anonymous host memory beside its VRAM (measured on GPU Node), and a restore at 12 GiB unloaded put the host
straight back under the 8 GiB yield threshold, so the keeper unloaded the model it had just loaded every
ten minutes, also in the middle of a Portfolio benchmark gate. The keeper takes that host cost as the
stored weights' size, raised by the `MemAvailable` drop it measures across its own load (a drop of more
than twice the stored size is ignored as another workload). The hold stays as a damper. Host workloads with an admission floor above 8 GiB (the Hub build needs 16 GiB) still have
to arrange memory themselves.

## Amendment 2026-11-03: external creative allocations

PrivateMuse renders ask ModelForge for 14 GiB through `creative.resource@1`. `gemma4:12b` takes 9.3 GB,
and the keeper only yields below 1.5 GiB free, so a queued allocation waited for memory the keeper would
not give up. PrivateMuse can unload the model itself (the owner's standing rule allows that for a waiting
GPU job), but the keeper reloaded it within 30-60 seconds, possibly before the grant or while ComfyUI was
loading. The keeper could not see the queue; it only reacted to memory that was already taken.

The worker now reads `GET /api/v1/agent/external-creative/demand` with its node credential at each keeper
check. The route returns two counts and nothing about projects or resources.

- **Queued.** The default model yields regardless of free memory: `queued` means the allocation did not
  fit, or waits behind one that did not. A queued allocation has no accelerator yet, so it counts on every
  node. It has no TTL either, so it counts only while its client polled it within the last 5 minutes
  (`QUEUED_DEMAND_WINDOW_SECONDS`); polling refreshes `updated_at`. A client that crashes therefore costs
  Portfolio at most 5 minutes.
- **Granted.** The default model does not load, but a resident one stays: the grant was made with it in
  place. Only a grant on this node with an unexpired `expires_at` counts, because nothing moves an expired
  grant out of `granted`.
- **Uncertain.** Does not count. It has no end except an operator's reconciliation, so it could keep the
  model out indefinitely; the memory rules above still apply to whatever is really running.
- **Afterwards.** The usual two consecutive checks apply, so the model returns 30-60 seconds after the
  last allocation ends. A batch with longer gaps reloads between renders and yields again at the next
  queued allocation.
- **Demand unreadable.** The keeper falls back to its memory rules, including during a rolling update
  where the control plane does not serve the route yet. Portfolio does not lose its default model because
  of a control-plane problem.

Limits of this amendment:

- The keeper is the only party this stops. Portfolio calls the shared Ollama directly with `keep_alive -1`,
  so a visitor's question during a queued or granted allocation still loads the model. Under `queued` the
  keeper yields again at its next check; under `granted` only the 1.5 GiB rule applies. A render can
  therefore still meet a reloaded model.
- Yielding is not instant: up to one check interval (30 seconds), and only while the worker is idle.
- While a render waits, Portfolio has a cold start. An allocation that can never fit (more than the GPU
  has, or other workloads such as Tdarr holding the memory) keeps the model out for as long as its client
  keeps polling. The bound on that wait belongs to the client.

## Amendment of 2026-12-22: the keeper is off on GPU Node

Portfolio no longer calls the shared Ollama: it asks the ITWorx AI Gateway (`local.text@1`), and the
owner's online-first policy of 2026-12-22 sends those requests to the online models, with local
inference only as fallback and for secrets. Nothing calls `gemma4:12b` directly anymore, so the keeper
held about 9 GB of VRAM and 8.5 GiB of host RAM for no caller. `MODELFORGE_OLLAMA_DEFAULT_MODEL` is
empty on GPU Node. An empty value now disables the keeper, as the Compose comment always said; before,
the worker rejected it as an invalid model name. Set the model again to restore the keeper.
