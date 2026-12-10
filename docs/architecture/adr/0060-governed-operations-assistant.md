# ADR 0060: Governed local operations assistant

Status: accepted for implementation; production qualification remains deployment-specific. The
runtime boundary is amended by [ADR 0061](0061-single-shared-ollama.md) (one shared Ollama).

Applications need bounded text advice with real local inference. The existing
`assistant.general@1` contract describes future multimodal, streaming and tool-call behavior and
is already immutable in the registry. We add the separate text-only `assistant.ops@1` contract.
The assistant has no execution authority, tools, cloud fallback or application credentials.

AppOps supplies redacted context and binds to the capability through its project credential.
The gateway resolves an approved stable deployment for production clients and runs the existing
placement, GPU lease, transient payload and typed worker protocol. LAB credentials can access
one explicitly approved experiment. A production client never falls back to a LAB experiment.

The `ollama` worker adapter connects to an operator-configured private server. This server is
dedicated to ModelForge, exposes no host port, has an internal worker-only Compose network, and
mounts a separate model store read-only. A shared mutable Ollama tag plus pre-call digest check
cannot establish immutability: Ollama's chat API addresses names. We therefore copy and verify an
already-installed manifest and every referenced blob into a dedicated store, create the alias
`modelforge-<full-manifest-sha256>:approved`, and mount that store read-only. The adapter checks the
exact manifest, GGUF weight identity, installed name/digest and runtime version before inference
and checks identity again after it. HTTP proxy inheritance and redirects are disabled.

The import service records distinct Model, ModelRevision (manifest digest), ArtifactSet and
ModelArtifact (weight digest), with verified node-local ArtifactLocations. Import does not approve
execution or production. Runtime profiles bind an immutable environment, GGUF set, manifest,
alias, CUDA-required placement, concurrency one and qualified context size (4096–8192). Profiles
may specify the optional immutable `ollama_think` launch setting as a boolean or the
level `low`, `medium`, `high`; omission retains `low`. Both gateway and worker reject coercion or
unknown values. The setting is covered by the profile fingerprint and qualification evidence,
and cannot be selected by a capability caller. Input
bytes plus output allowance and template margin must fit that context; oversized input fails
instead of relying on silent truncation. Only completed final text and bounded usage leave the
worker; private reasoning is not returned or persisted.

Production approval requires current compatibility evidence, a successful exact GPU text probe,
verified unload, supply-chain/license review and a persisted completed LLM evaluation for the
same candidate, artifact set, profile, node and environment fingerprint. At least three distinct
immutable suite cases must pass, all declared thresholds must pass, and latency/VRAM evidence must
exist. An approved deployment and its resource envelope remain immutable and auditable.

For Ollama/GGUF, static resource evidence records only verified weight bytes as a lower bound.
Runtime and KV-cache overhead remain unknown, so a non-blocked assessment still requires a probe.
Completion and approval require exact GPU/context sample provenance, observed capacity fit,
Ollama-reported model size/VRAM evidence for the existing 98% GPU residency floor, and measured reclaim
within at most 128 MiB of baseline. A file-size estimate cannot substitute for those measurements.

External Ollama residency survives a Python subprocess exit. Failed starts and functional probes
therefore attempt explicit unload; uncertain cleanup retains ownership in the serving engine.
The probe parent also cleans up its exact lease after a timeout or child crash. Unknown external
residency is not reported as cold or silently adopted.

`/check` returns credential scope plus selected deployment readiness and provenance without
inference. `ready` means the current approved deployment is eligible for serving; it does not mean
the model is already GPU-resident. A real `/invoke` remains the evidence of a working model.

See [the operator runbook](../../operations/APPOPS_ASSISTANT.md). This increment adds no database
tables or migration. It can be backported onto the live schema line after exact-source qualification;
it does not authorize promotion of unrelated RC schema or features.
