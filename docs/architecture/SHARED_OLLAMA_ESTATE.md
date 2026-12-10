# Shared Ollama estate

Some applications call the host's shared Ollama directly instead of a capability (ADR 0061, ADR
0062). ModelForge neither serves nor manages those models, but an operator managing the model
estate has to see them. The Models view therefore shows a **Shared Ollama** panel, backed by
`GET /api/v1/models/shared-ollama`.

This is an observation, not a second serving path. Rule 1 of the implementation contract still
holds: a model listed here is an exception waiting to be moved behind a capability or retired, and
the panel offers no load, replace or delete action.

## How it works

1. The runtime worker, while idle, reads Ollama's `/api/tags` and `/api/ps` at most once every
   `MODELFORGE_RUNTIME_WORKER_OLLAMA_INVENTORY_SECONDS` (default 60; 0 disables it) and sends the
   result to `PUT /api/v1/agent/ollama-inventory` with its node credential. It only reads.
2. The control plane keeps the latest report per node in Redis for 300 seconds. Like GPU
   telemetry it is current truth: it is not written to PostgreSQL, not part of a backup and not
   restored. After an API or Redis restart the panel reads "no report" until the next one arrives.
3. The response sets the observed models against `config/estate/shared-ollama.yaml`, where each
   directly-used model is declared with its purpose and consuming applications. Ollama does not
   record which client requested which model, so consumers are declared, not measured.

## Statuses

| Status | Meaning |
| --- | --- |
| `in_use` | Stored and declared with at least one consumer |
| `unclaimed` | Stored, but no application declares it: a cleanup candidate to investigate |
| `missing` | Declared, but not stored: a consumer is configured for a model that is gone |
| `managed` | A `modelforge-<digest>:approved` alias served through the gateway |

With no report in the retention window the node is shown as unobserved, and with Ollama
unreachable nothing is reported as missing. Neither case is presented as an empty estate.

## Keeping the manifest honest

The manifest is maintained by hand from each application's own configuration. When an application
changes its model, change the manifest in the same piece of work; the `unclaimed` and `missing`
rows are how a stale manifest shows itself.

## Rollout

The control plane and console change needs no schema migration (schema stays `20260909_0032`).
The worker change produces a new runtime-worker image, and the exact worker image digest is part
of the qualified runtime environment for `assistant.ops`: requalify it before the new image
serves production. Until the new worker runs, the panel shows the node as unobserved; a newer
worker against an older control plane has its report refused and carries on.
