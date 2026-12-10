# ModelForge v1.2.4 — governed AppOps operations assistant

This release adds `assistant.ops@1`, a typed text capability for grounded operations questions.
Applications bind to the capability through the ModelForge gateway. The assistant has no tools or
action execution, caller-selected models, runtime origins or hidden inference fallback. Existing
capability bindings are preserved. Upgrade classification: behavioral, through explicit onboarding
and promotion of the new capability; no embedding change or reindex is included.

The assistant uses a private Ollama runtime with verified GGUF artifacts, an immutable manifest
alias, an exact runtime version/image and governed GPU leases. Static compatibility records weight
bytes as a lower bound and requires a probe for unknown runtime overhead. Qualification requires
measured baseline, loaded, inference and reclaimed GPU memory, an observed peak below capacity,
and GPU residency of at least 98% of model size. A production approval also requires three
distinct persisted benchmark cases with enforced success, latency and resource thresholds.

## Source, schema and deployment evidence

The assistant API and runtime-worker image source is
`754fd3d74c4b99a3afdc92f961e4e1ad5051a34c`. The subsequent release-documentation correction
changes examples, documentation and a version-contract assertion only; the runtime code is
identical. Running images built from `754fd3d74c4b99a3afdc92f961e4e1ad5051a34c` retain that
reported source identity. Record their exact OCI digests and acceptance evidence separately.

The live-baseline backport retains schema `20260909_0032` and agent protocol 1. It does not upgrade
to the 1.3 RC schema. Earlier supported schema sources require the documented migration chain;
the historical schema-0024 v1.2.3 hotfix image is not compatible with a schema-0032 database.
See [the upgrade procedure](UPGRADE.md) and [assistant qualification](operations/APPOPS_ASSISTANT.md).

Source validation for the assistant/resource change: 50 targeted backend tests, 32 runtime-worker
tests, full backend strict type checks and changed-module lint checks. These checks do not establish
live GPU fit or grant production model approval. Exact-image restored-database rehearsal, runtime
qualification, scoped credential handoff and AppOps acceptance remain deployment gates.

## Known limitations

The assistant requires the configured private Ollama service, immutable local artifacts and a
qualified CUDA GPU/profile. Older probe results without complete resource evidence must be rerun.
Probe peaks are sampled measurements, not a claim of a continuously observed per-request maximum.
The AppOps profile uses context length 8192 and limits complete input to 6912 UTF-8 bytes, reserving
output/template headroom. Credential values and raw inference bodies must remain outside logs,
screenshots and release artifacts. This release does not expose a general chat or shell endpoint.
