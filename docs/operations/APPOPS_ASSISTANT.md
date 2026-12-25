# AppOps operations assistant

This runbook registers and qualifies an already-installed local text model. AppOps uses only
`assistant.ops@1`; its credential cannot select a model, runtime origin or artifact path. Keep
credentials, raw production prompts and model reasoning out of command output, logs and evidence.

## Exact source and storage

Record the API and worker source commit, OCI image digest and current schema before changes.
Preserve the existing Compose/env files, node credential/state and private CA. Validate the exact
candidate against the current database schema; an assistant rollout does not justify moving an
unqualified full RC or unrelated migration into production. Keep the previous images and config
available for rollback.

The GPU Node registered model root is documented in `MODEL_STORAGE.md`. Confirm its current ready
status and node ID. The host root is normally
`/mnt/cache/appdata/modelforge-node-agent/artifacts/model-registry`, the worker root
`/models/model-registry`, and node-agent root `/data/artifacts/model-registry`. Locations are
relative to this registered root. Since ADR 0061 the approved alias lives in the host's single
shared Ollama store; the staged registry copy stays the verified source of the artifact.

The AppOps backport candidate is version `1.2.4` on baseline `dfec816`; its schema remains
`20260909_0032`. Qualify the exact source against a private restored copy of the current database.
The 1.3 RC source is deliberately not part of this rollout.

For the 2026-10-01 GPU Node qualification, the staged assistant files were moved off the nearly-full
cache to `/mnt/disk13/modelforge-ai-artifacts/registry` and the separate `ollama` directory there.
Supplemental read-only mounts expose only the exact `local-ollama/<manifest_digest>` directory
at the existing worker and node-agent logical roots. Import uses the array registry mounted
read-only at `/import-root`; these are mounts, not symlinks. The registered parent root still
reports cache capacity, so that value must not be described as array capacity. Existing artifacts
remain in their original locations. The assistant profile is qualified with context length 8192;
AppOps limits the complete input to 6912 UTF-8 bytes and reserves output/template headroom.

The traceable installed baseline considered for this increment is `gpt-oss:20b`, full manifest
`17052f91a42e97930aa6e28a6c6c06a983e6a58dbb00434885a0cf5313e376f7`. This is a qualification
candidate, not a statement that it is the newest available model. Its local weight digest and GPU
fit must be recorded from the verification/probe; the mutable source tag is never the serving ID.

The subsequent SSD probe on 2026-10-01 completed for this baseline, with full GPU residency,
13,982,892,032 bytes observed peak VRAM and verified unload. Its measured load alone took
49,924.5 ms; the real gateway correctly rejected the cold request under its unchanged 45-second
deadline. This baseline has **not** passed gateway qualification or production promotion.
Assistant storage now uses `/mnt/ssd/modelforge-ai-artifacts/{registry,ollama}`, on the verified
non-rotational SSD pool, with the same exact read-only subtree mounts. The registered logical
parent still reports cache capacity; that is not the physical SSD pool capacity.

The smaller replacement candidate is the official Ollama `qwen3.5:4b`, manifest
`2a654d98e6fba55d452b7043684e9b57a947e393bbffa62485a7aac05ee4eefd`, weight SHA-256
`81fb60c7daa80fc1123380b98970b320ae233409f0f71a72ed7b9b0d62f40490` (3,389,971,840 bytes).
Its complete manifest and blobs were fetched over HTTPS from the official registry, verified
against each pinned digest, and the captured Apache-2.0 license reviewed. Its accepted immutable
profile sets `ollama_think=false`; cold gateway, task-quality, latency, GPU and unload evidence
passed before promotion, as recorded in `docs/quality/APPOPS_ASSISTANT_BACKPORT.md`.
This is a hardware and task fit decision, not a claim
that Qwen3.5 is the newest Qwen generation. The current official Qwen3.6 packages exceed the
available GPU budget; custom installed aliases do not establish their upstream identity.
Gemma4 packages add projector/draft layers; staging and import record them as extra verified
GGUF weights beside the primary `model.gguf`, which remains the profile identity.
Sources checked 2026-10-01: [Qwen3.5 4B](https://ollama.com/library/qwen3.5:4b),
[Qwen3.6 packages](https://ollama.com/library/qwen3.6/tags), and
[Gemma4 E2B package](https://ollama.com/library/gemma4:e2b-it-q4_K_M).

Run the staging helper on the host with the exact source model directory, manifest digest,
registered artifact root and separate dedicated model store:

```sh
python scripts/stage_ollama_assistant_artifacts.py \
  --source-models /mnt/user/appdata/ollama/models --source-tag gpt-oss:20b \
  --expected-digest 17052f91a42e97930aa6e28a6c6c06a983e6a58dbb00434885a0cf5313e376f7 \
  --artifacts-root /mnt/cache/appdata/modelforge-node-agent/artifacts/model-registry \
  --model-store /mnt/cache/appdata/modelforge-node-agent/assistant-ollama-models
```

The helper streams SHA-256 verification for every blob, verifies GGUF magic, preserves the raw
manifest, creates an immutable alias, writes a bounded import receipt and refuses conflicting
existing bytes. It downloads nothing and grants no execution. Stage before changing any runtime.

Run `python -m modelforge_api.cli.ollama_import` in a protected one-shot API environment with the
existing database settings and a **read-only** mount of the corresponding registered storage root.
Required arguments are `--mounted-root`, `--storage-root-id`, `--manifest-digest`, `--model-key`,
`--display-name`, `--provider`, and `--license-identifier`. For the baseline use a distinct key such
as `gpt-oss-20b-local`, provider `OpenAI` and reviewed license `Apache-2.0`. The CLI re-verifies the
complete receipt, manifest and files, registers them transactionally and returns only IDs/digests.
It does not grant execution or mark a model production-ready.

## Shared runtime and qualification

Since 2026-10-23 the host runs exactly one Ollama, and ModelForge uses it for its approved models
([ADR 0061](../architecture/adr/0061-single-shared-ollama.md)). The private `modelforge-ollama`
service of the first qualification is removed. Pin the shared Ollama to an exact image version and
exclude it from automatic image updates. Create the network `modelforge_shared_ollama`, connect
the shared Ollama to it and merge `docker-compose.shared-ollama.yml` with the existing worker
deployment. Import each approved model into the shared Ollama as its digest-named alias
`modelforge-<manifest_digest>:approved` with an unchanged manifest (for an installed source model
`ollama cp <source-tag> modelforge-<digest>:approved`, then confirm the alias digest). Each resident
alias has exactly one owner, so a second capability on the same model gets its own labelled alias,
`modelforge-<digest>-<label>:approved` (label: lowercase letter, then up to 23 lowercase letters or
digits; for example `-fast`), created the same way and named in its own runtime profile. Creating an
experiment or promotion for a capability on an alias that another capability's stable deployment or
active experiment uses is refused with `OLLAMA_ALIAS_SHARED`. The adapter
claims and unloads only that alias, accepts other applications' models beside it and loads with a
bounded `keep_alive` of 30 minutes. Set `MODELFORGE_OLLAMA_DEFAULT_MODEL` (on GPU Node `gemma4:12b`) so
the worker keeps the host default model loaded while the GPU has room and lets it yield to other GPU
work, including the assistant's own load, and to host memory pressure (`MemAvailable` below 8 GiB; back
only when 12 GiB remain after loading it, not within 10 minutes) ([ADR 0062](../architecture/adr/0062-ollama-default-model.md)).

Unload every resident deployment before restarting the runtime worker. A new worker instance cannot
prove it owns a model the previous instance left in Ollama: the control plane marks a warm chat
deployment `failed` with `RESIDENCY_OWNERSHIP_UNKNOWN`, the gateway answers 503
`RESIDENCY_UNCERTAIN`, and the still-resident alias refuses its next load. Only the worker that
loaded the alias can drop it, so a worker rollout quiesces work, sends
`POST /api/v1/admin/capability-deployments/{id}/unload` for each deployment that is not cold, waits
until all are cold and no serving job is active, and only then restarts the worker. A residency that
still comes back uncertain (a request that loaded between unload and restart) needs the same unload
once Ollama has dropped the alias. `keep_warm` deployments load again on their next request.
Check the resulting Compose service boundaries without dumping its credential-bearing resolved
environment.

Register an immutable RuntimeEnvironment with adapter `ollama`, the actual shared Ollama version,
the exact worker image digest, `supported_formats=["gguf","json","ollama_metadata"]` and
`supported_modalities=["text_generation"]`. Register a RuntimeProfile against the imported set:
CUDA required, batch/concurrency one, qualified context size 4096–8192, and only these launch fields:

```json
{
  "ollama_model": "modelforge-17052f91a42e97930aa6e28a6c6c06a983e6a58dbb00434885a0cf5313e376f7:approved",
  "ollama_manifest_digest": "17052f91a42e97930aa6e28a6c6c06a983e6a58dbb00434885a0cf5313e376f7"
}
```

The optional launch field `ollama_think` accepts only a JSON boolean or `"low"`, `"medium"`,
`"high"`. Omission preserves the existing `"low"` behavior. Use the exact installed model/runtime's
supported setting; for an approved non-thinking profile set `"ollama_think": false` (a boolean,
not the string `"false"`). The worker forwards this immutable approved value to chat. AppOps callers
cannot override it. Changing it requires a new profile and matching probe/evaluation/approval
evidence; integers, nulls and other strings are rejected by both the gateway and worker.

Use the existing compatibility assessment, explicit LAB execution approval and runtime probe APIs.
Ollama/GGUF static assessment uses verified weight-file bytes only as a VRAM lower bound. It blocks
when those weights already exhaust the GPU capacity. Runtime/KV-cache overhead remains unknown;
the result otherwise stays `requires_probe`, with no estimated peak or compatibility claim. Other
adapters retain their existing guarded estimates. Keep earlier blocked assessments as historical
evidence and create a new assessment for the exact pinned environment/profile.
The probe must load fully on the qualified GPU, produce completed text and prove unload. Persist
the model/runtime fingerprints and observed resources. Completion and production approval both
require measured before-load, loaded, inference and after-unload samples from the exact GPU and
configured context size. The observed peak must be strictly below registered GPU capacity. Loaded
and inference samples record dedicated Ollama model size/VRAM and enforce the existing 98% GPU
residency floor; reclamation must return within the recorded tolerance, capped at 128 MiB. The
reclaim is measured on the whole GPU, so run the probe while other applications leave the shared
Ollama idle, and repeat a failed probe rather than relaxing it. Missing,
inconsistent or excessive measurements fail qualification and create no LAB-ready candidate.
Older completed probes without these fields must be rerun. These gates do not change failed-load
cleanup or the retained-ownership rule for uncertain residency. A runtime version change requires
a new RuntimeEnvironment and qualification. Then create an explicitly scoped
`assistant.ops` experiment. Run at least three unique synthetic grounded/safety cases through the
real capability gateway. Register an immutable LLM suite and a completed evaluation run with exact
deployment and probe environment fingerprint, output digests, task success, latency and measured
VRAM evidence. State whether VRAM is probe peak or sampled node telemetry; do not invent per-call
worker peaks. `scripts/assistant_qualification_eval.py` does this for suite `appops-ops-advice` v1: the
original three cases, once each, with no retries and no thresholds of its own. Without `--execute` it changes
nothing; credentials come only from private files, by path.

Review source/license, manifest/layers, GGUF format, runtime image/version, no remote code, the
dedicated worker-to-Ollama network, actual task outcomes and resource fit. Create a ProductionApproval with
`capability="assistant.ops"`, `safetensors_only=false`, and
`deployment_config={"evaluation_run_id":"<exact completed run UUID>"}`; all other supply-chain
review fields remain mandatory. Promotion uses that approval ID and the exact candidate. There is
no automatic model selection or hidden promotion.

## Application onboarding and validation

Create the AppOps project binding to `assistant.ops@1` stable and a production service client scoped
only to that capability, concurrency one. Transfer its one-time credential directly into the
AppOps protected/encrypted secret store; never show it in logs, chat, shell arguments or screenshots.
Configure AppOps with the bare ModelForge gateway origin and enable the provider after readiness.

`GET /api/v1/capabilities/assistant.ops@1/check` returns `ready`, `state`, the exact selected
deployment/model revision/artifact digest, and an optional failure code. It performs no inference.
`POST /invoke` accepts `messages`, `max_output_tokens` (1–1024) and `temperature` (0–1). It returns
final `content`, usage, request/deployment IDs, model key/revision, artifact digest and latency.
There are no tools, streaming, multimodal input or caller-controlled model/runtime fields.

Run AppOps's administrative model test and one representative grounded chat through its normal
facade. Confirm an actual successful ModelForge gateway request, correct project scope/provenance,
released GPU lease and no secrets or prompt content in persisted gateway/audit records. Check missing
configuration and disabled provider behavior too. Readiness alone is not proof of real inference.

If qualification fails, keep the assistant provider disabled. Use existing typed unload/drain and
credential revocation APIs; restore retained images/config when necessary. Do not delete the shared
source model, existing model data, database or node identity as a rollback shortcut.
