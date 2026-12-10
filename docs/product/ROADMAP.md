# Product Roadmap

Next implementation sequence: [approved serving transitions, consumer cutover and project action](SELECTED_MODEL_REPLACEMENT_PLAN.md). The lifecycle packet now connects approval to the real stable route with durable generation, exact rollback and a live gateway route test. Changed embedding identities stay blocked pending trusted consumer cutover and live consumer qualification.

Current integration: [deployed-lineage convergence](../architecture/adr/0057-deployed-lineage-convergence.md)
preserves the separately deployed creative schema 0032 and adds hub state through
0033. Earlier canonical 0029/0030 revision meanings conflict with that deployed
lineage; they must not be stamped or deployed over it. Upgrade/restore and release
qualification of this integrated source remain pending.

Current scope: [central model hub refinement](CENTRAL_MODEL_HUB_SCOPE.md), accepted
2026-09-09. Prioritize selected models serving projects and a bounded
notice/compare/replace/rollback journey. This supersedes broad research-oriented
RC scope; release safety and actual qualification remain required.

Active RC execution plan: [detailed RC-ready roadmap](RC_EXECUTION_ROADMAP.md).
This dependency-ordered program uses Astra Orchestrator Plus and covers every RC gap,
implementation packet, verification gate and external qualification requirement.

Current readiness and remaining RC work: [2026-09-07 review](../quality/READINESS_REVIEW_2026-09-07.md).
Completed historical milestones do not close the remaining RC operator journeys.

Selected-model comparison intents now persist one pinned current/candidate pair, scoped consumer
claims, cancellation/expiry and atomic evaluated results. The Console can create and inspect the
intent. ExampleRAG now has a dedicated selected-comparison consumer operator merged to `main` through
PR #9; it uses exact stable/candidate gateway calls, pinned collections and retained request IDs.
Its targeted and managed full contract tests are green, but live consumer execution,
replacement/reindex qualification and final RC qualification remain open. Existing `examplerag-modelforge-evaluate` output is not a
substitute. See [comparison operations](../operations/SELECTED_MODEL_COMPARISONS.md).

RC-01 configuration execution: safe override preview/apply, audited revisions and config transfer
are implemented with managed and browser verification. See [current evidence](../quality/RC01_CONFIGURATION_VERIFICATION.md).
Named viewer/operator/admin keys and a bounded, attributable Console session are now implemented;
see [operator access](../operations/OPERATOR_ACCESS.md). The bounded write-only Hugging Face
control-plane secret lifecycle is integrated with managed validation; see
[secret evidence](../quality/RC_P01_SECRET_SLOTS.md). Live provider, external root-key and
node-credential qualification remain open. Optional OIDC is not implemented by these changes.

RC-02 project workflow execution: persisted onboarding, scoped key overlap/revocation, gateway
connectivity and lightweight clients are implemented; verification is tracked in
[RC02_PROJECT_VERIFICATION](../quality/RC02_PROJECT_VERIFICATION.md). Production and consumer
qualification remain separate gates.

The milestones are dependency-ordered. Do not skip foundational contracts to reach visible UI features earlier.

## M0 — Product foundation

**Status: COMPLETE (2026-08-24).** Evidence: strict capability/project/policy/benchmark
manifests; lifecycle and promotion guards; M0 relational schema and reversible Alembic baseline;
append-only audit foundation; versioned registry/system API; route-based UI foundation; 21 domain,
negative, persistence and API tests; lint/type/build/Compose checks; and an isolated PostgreSQL + API +
web container smoke test. See `docs/architecture/M0_FOUNDATION_CONTRACTS.md` and ADR-0005.

Deliver:

- architecture and ADR validation;
- domain schema draft;
- capability contract schema;
- lifecycle state machines;
- initial threat model;
- test strategy;
- project coding standards.

Gate: design supports exact revision provenance, migration classes and one-GPU scheduling without coupling projects to model IDs.

**Gate result: PASS.** M1 starts with compute-node/accelerator persistence plus an NVML collector that
preserves unknown/unsupported fields instead of inventing values.

## M1 — Hardware plane

**Status: COMPLETE (2026-08-25).** Evidence: persistent compute-node, accelerator, storage,
latest-telemetry and inventory-run state; typed host/NVML collectors; idempotent reconciliation;
deterministic hardware fingerprinting; hardware API and UI; audit events; 35 backend and 4 frontend
tests; reversible PostgreSQL migrations; base/no-GPU and NVIDIA-overlay container smoke tests; and a
real NVML/API/UI validation on the GPU available in the execution environment. See
`docs/architecture/HARDWARE_PLANE.md`, ADR-0006 and `docs/quality/M1_VERIFICATION.md`.

Deliver:

- compute-node/accelerator persistence;
- NVIDIA/NVML discovery;
- driver/CUDA inventory;
- GPU utilization/VRAM/temp/power telemetry;
- host RAM/CPU/storage telemetry;
- hardware fingerprint.

Gate: metrics survive absent/unsupported NVML fields without falsifying data.

**Gate result: PASS.** Missing NVML, no NVIDIA device and individual unsupported metrics preserve
typed availability instead of becoming zero or fabricated facts. The original local integration ran
on the RTX 3050 Ti Laptop GPU; the actual Unraid RTX 4080 SUPER route was subsequently completed as
the M1.5 external-server acceptance.

## M1.5 — Remote compute node agent and target-server onboarding

**Status: COMPLETE (2026-08-25).** Evidence: versioned
outbound agent protocol; hash-only single-use enrollment and node-scoped credentials; multi-node
identity, liveness, roles, labels and eligibility; server-received ordering; standalone non-root agent
container; central API/UI onboarding and detail views; 44 backend, 5 agent and 6 frontend tests;
PostgreSQL migration round-trips; persistent workstation RTX 3050 Ti integration; and real Unraid
RTX 4080 SUPER NVML, recreation, liveness, security and browser validation.
See `docs/architecture/NODE_AGENT_PROTOCOL.md`, ADR-0007,
`docs/operations/SERVER_AGENT_DEPLOYMENT.md` and `docs/quality/M1_5_VERIFICATION.md`.

Gate: a separate compute node can enroll without inbound SSH, publish real hardware state, retain
stable node/GPU identity across restart, become stale/offline, recover, and have credentials revoked.

**Gate result: PASS.** GPU Node is onboarded as the primary-inference/production-eligible node and the
workstation remains a separate lab/auxiliary node. Both use outbound authenticated agent traffic;
the actual RTX 4080 SUPER retained stable node/GPU identity through repeated scans, recreation and
offline recovery. M1.5 did not widen into runtime execution.

## M2 — Model registry

**Status: COMPLETE (2026-08-25).** Evidence: PostgreSQL-backed model CRUD; exactly 15 idempotent
candidates; exact immutable revisions; content-addressed source and N-source derived artifacts;
node-scoped multi-location storage with fail-closed capacity guards; streaming SHA-256
good/corrupt/missing paths; dependency-reporting HTTP 409 deletion; append-only audit actions;
paginated typed API; operational list/detail UI; reversible `20260825_0004` migration; and real
cache-backed GPU Node storage validation without a model download. See `docs/architecture/MODEL_REGISTRY.md`,
`docs/architecture/ARTIFACT_PROVENANCE.md`, ADR-0008, `docs/operations/MODEL_STORAGE.md` and
`docs/quality/M2_VERIFICATION.md`.

Deliver:

- model/revision/artifact/derived-artifact schemas;
- registry CRUD;
- provenance views;
- dependency-safe deletion rules;
- import existing local cache inventory.

Gate: same model can have multiple immutable revisions and runtime variants.

**Gate result: PASS.** Revision identity is exact and immutable, artifact paths are not identity,
derived variants retain ordered multi-source transformation provenance, and unsafe deletion or
unknown/over-reserve placement is blocked with explicit evidence.

## M3 — Hugging Face integration

**Status: COMPLETE (2026-08-25).** Evidence: official provider boundary; live search and exact
metadata refresh for all 15 candidates; upstream snapshots/file inventories; immutable explicitly
approved plans; node-owned leases; resumable quarantine downloads; streaming SHA-256 and static
Safetensors/config inspection; atomic set promotion; real GPU Node download of 10 files / 1,207,470,234
bytes; API/UI provenance; 78 backend, 17 agent and 13 frontend tests; reversible `20260825_0005`
migration; and browser/API/storage acceptance. See the M3 architecture/security documents,
ADR-0009 through ADR-0011, and `docs/quality/M3_VERIFICATION.md`.

Deliver:

- search/discovery;
- metadata snapshots;
- revision-to-commit resolution;
- cache inspection;
- controlled download jobs;
- discovery filters for capabilities and hardware.

Gate: discovery cannot implicitly approve or deploy a model.

**Gate result: PASS.** Discovery and plan creation move no bytes; execution requires explicit plan
approval; only the target GPU Node agent can claim the typed job; local integrity does not approve or
run model code. No inference or transformation was performed.

## M4 — Runtime compatibility and runtime plane

**Status: COMPLETE (2026-08-25).** Evidence: first-class immutable runtime environments/profiles,
reproducible static assessments and staleness, exact-set LAB execution approval, typed node-local
worker leases, isolated offline SentenceTransformers execution, real GPU Node Qwen3 embedding probes,
layered health/NVML/load/unload evidence, LAB_READY candidates, operational UI and 158 green tests.
See the M4 runtime documents, ADR-0012 through ADR-0014 and `docs/quality/M4_VERIFICATION.md`.

Deliver:

- security/license decision over M3 evidence;
- artifact-set/runtime compatibility probes;
- reproducible runtime profiles;
- vLLM, Transformers, Diffusers and llama.cpp adapter boundaries;
- worker isolation behind the future gateway;
- explicit lab exception workflow.

Gate: only verified, compatible and explicitly approved artifact sets can be loaded, and runtime
workers remain private behind the ModelForge boundary.

**Gate result: PASS.** The exact verified Qwen3-Embedding-0.6B set loaded on GPU Node, produced a
finite `[1,1024]` vector offline and returned VRAM to baseline. The resulting candidate is LAB_READY
and explicitly not production-active.

## M5 — Capability Serving, Gateway & GPU Scheduling

Deliver private capability endpoints for proven LAB_READY candidates, capability-first gateway
routing, explicit GPU residency/load-on-demand, leases/resource envelopes, priority/queue bounds,
OOM protection and project-independent authentication. Preserve M4 execution approval and evidence.

Gate: projects bind to capability contracts, never model paths; runtime workers stay private; GPU
placement cannot starve production workloads; no candidate becomes production-active implicitly.

**Gate result: PASS.** `rag.embedding@1` is served through authenticated native and OpenAI-compatible
Gateway routes on GPU Node. Exact production approval, immutable deployment/embedding identity,
database-backed scheduling/leases, bounded queueing, load-on-demand residency, allocator-based VRAM
reclaim, restart reconciliation and live browser operations are verified in
`docs/quality/M5_VERIFICATION.md`.

## M6 — ExampleRAG Integration, Shadow Reindex & Evaluation Foundation

Deliver the first real external capability consumer, a separately identified and resumable shadow
embedding migration, immutable project-specific evaluation suites, bounded per-case retrieval
evidence and comparable current-vs-shadow runs. Keep production retrieval unchanged and make
promotion eligibility advisory only.

Gate: the real path is ExampleRAG → scoped `rag.embedding@1` credential → Gateway → Scheduler → GPU Node;
the full pinned corpus is validated in a distinct Qdrant collection; the same reviewed suite is run
against current and shadow; no alias cutover is performed.

**Gate result: PASS.** The complete 597-chunk corpus was shadow-indexed through the scoped production
capability path, 33 reviewed cases were run current-versus-shadow, and all release gates passed. The
shadow is correctly **not eligible** because three critical cases regressed; no alias cutover was
performed. Evidence is in `docs/quality/M6_VERIFICATION.md`.

## M7 — Model Comparison, Reranking & Advisor Evidence

**Status: PASS WITH DOCUMENTED CANDIDATE BLOCKERS (2026-08-25).** End-to-end latency is decomposed
and warm Gateway p50 improved by 83%; retrieval-aware Qwen 0.6B was isolated, reindexed and evaluated
on the immutable M6 suite; Qwen 4B and BGE-M3 have live VRAM and supply-chain blockers; comparison
and deterministic Advisor evidence are first-class and visible. Both evaluated candidates remain
`KEEP_CURRENT`, production is unchanged, and reranking is deliberately deferred. See ADR-0022,
ADR-0023 and `docs/quality/M7_VERIFICATION.md`.

Use the immutable M6 ExampleRAG suite to compare additional embedding candidates and, later, a fixed
reranking stage. Advisor conclusions may consume local evidence only after comparability and
promotion-policy checks; M7 must not redesign the M6 evaluation foundation.

## M8 — Reranking Optimization & Expanded Safe Model Discovery

**Status: PASS WITH DOCUMENTED CANDIDATE BLOCKERS (2026-08-26).** M7.1 first established the
private canonical Gitea baseline. M8 then delivered first-class `rag.reranking@1`, immutable
fixed-top-40 candidate pools, retrieval-pipeline identities, real ExampleRAG reranking evaluations,
safe bounded embedding discovery and deterministic pipeline Advisor evidence. Qwen3-Reranker-0.6B
regressed both evaluated pipelines. Multilingual E5-large-instruct improved aggregate retrieval but
failed critical-regression, license and latency hard gates. Qwen3-Embedding-4B remains GPU-fit
blocked and BGE-M3 remains supply-chain blocked. Production is unchanged. See ADR-0024 through
ADR-0027 and `docs/quality/M8_VERIFICATION.md`.

Gate: real control and reranked results consume identical frozen pools; unsafe/oversized candidates
remain blocked with unknown quality; Advisor hard gates beat aggregate gains; no automatic cutover.

**Gate result: PASS WITH DOCUMENTED CANDIDATE BLOCKERS.** The architecture and live evidence are
complete, but none of the candidates is promotion-eligible. M9 is intentionally not selected by
this milestone; it requires a separate evidence-based direction.

## M9 — Broader Model Discovery & Additional Capabilities

**Status: PASS WITH DOCUMENTED CANDIDATE BLOCKERS (2026-08-26).** M9 broadens the
capability plane with typed `document.ocr@1`, `vision.embedding@1` and
`speech.transcription@1`; specialized offline runtimes; immutable modality-specific evaluation;
resource classes; capability Advisor states; installation rationale; and a modality-aware Lab.
Embedding discovery remains bounded and reuses the immutable ExampleRAG suite. New deployments remain
LAB and the ExampleRAG production alias is unchanged.

Gate: all three mandatory modalities require a verified exact artifact, real GPU Node probe and
ResourceEnvelope, scoped gateway request, typed output, local evaluation evidence and verified
unload/reclaim. Preferred candidates may remain blocked when a safe alternative proves the
capability.

Gate result: all three mandatory execution paths are proven. SigLIP2-base and Whisper turbo satisfy
their typed evaluation thresholds without automatic promotion. TrOCR-small proves the OCR platform
path but is quality-blocked. E5-base improves aggregate retrieval but has one critical regression
and excessive p95 latency, so ExampleRAG production remains unchanged.

## M10 — Advanced Residency & Multi-Capability GPU Scheduling

**Status: PASS WITH DOCUMENTED EXTERNAL-PRESSURE LIMITATIONS (2026-08-26).** M10 adds NVML-truth
accounting without double counting, versioned placement policy and dry-runs, multi-capability
residency, managed-idle eviction, external-pressure hysteresis, bounded QoS, exact-identity restart
reconciliation and the GPU scheduling cockpit. Real GPU Node pair/triple residency, priority,
restart-recovery and a ten-cycle lifecycle soak passed. Extreme pressure refusal is proven with the
production planner against controlled telemetry because external workloads were not disturbed to
manufacture live saturation. Vision/ASR promotion remains separate. See ADR-0029 and
`docs/quality/M10_VERIFICATION.md`.

## M11 — Real Project Integrations

**Status: PASS WITH DEFERRED EXTERNAL VALIDATION (2026-08-26).** M11 operationalizes scoped project clients, credential rotation,
immutable project-fit evidence, cross-project usage and “Why Installed”. ExampleRAG's unchanged Ollama
production path is restored and its authoritative 33-case evaluation is green. ExampleVision now has real
capability-first vision indexing/query and speech transcription shadow flows; 80 references and all
four ASR cases completed without gateway errors, QoS and unload/reclaim passed, and production stayed
unchanged. OCR remains honestly `PLATFORM_READY / NO_PRODUCTION_MODEL` after a license/security
preflight blocker.

Owner-photo project validation remains absent and is not claimed as passed. It is now the separate
`POKEVAULT_VISION_PRODUCTION_VALIDATION` gate for any future scanner promotion. Catalog-artwork
technical queries cannot supply real-photo Recall or critical-misidentification evidence;
`VISION_AUTO_ACCEPT=false`, human confirmation remains authoritative, project production fit remains
`REQUIRES_MORE_EVIDENCE` and production action is `NONE`. See ADR-0031 and
`docs/quality/M11_VERIFICATION.md`.

## M12 — Lifecycle

**Status: PASS (2026-08-26).** M12 adds independent lifecycle dimensions, versioned evidence-bound policies and
requests, immutable promotion plans and rollback snapshots, capability-sensitive canary/shadow,
operation journaling and restart reconciliation, deprecation/supersession/retention, dependency-aware
cleanup and a dedicated operator workspace. Approval is not promotion, project fit is not platform
readiness, embedding spaces are never traffic-mixed and external workloads remain unmanaged.

Evidence: real ExampleVision/OCR/ASR production requests were blocked; a real three-request GPU Node LAB
canary, explicit commit, measured rollback, controlled abort, restart recovery and registry cleanup
block passed; migrations are reversible; all regression gates passed; ExampleRAG and ExampleVision
production state remained unchanged. See `docs/quality/M12_VERIFICATION.md` and ADR-0032–0034.

## M13 — Migration engine

Deliver:

- `requires_reindex` migration workflow;
- shadow indexes;
- backfill tracking;
- validation hooks;
- atomic cutover contract;
- rollback retention.

Implement adapters for ExampleRAG and ExampleVision only after generic migration contracts exist.

**Status: PASS (2026-08-27).** M13 has immutable generic plans,
guarded transitions, typed ExampleRAG adapter contracts, bounded resumable checkpoints, versioned
validation, shadow sessions, external-truth cutover journals, exact rollback snapshots,
reconciliation, schema-breaking safety boundaries and an operator workspace. Two full real isolated
ExampleRAG reindex rehearsals proved interruption/resume, QoS, atomic cutover, rollback and crash
reconciliation while all production state and final regression gates remained unchanged. See
`docs/quality/M13_VERIFICATION.md` and ADR-0035–0037.

## M14 — Observability

Deliver:

- dashboard histories;
- structured logs;
- correlation traces;
- failure taxonomy;
- capability/project health;
- runtime health probes;
- alert/event feed.

**Status: PASS (2026-08-27).** M14 adds an explicit typed telemetry contract,
operator-isolated Prometheus export, first-class SLIs and immutable SLO policy
revisions/evaluations, production error budgets with multi-window burn rates, deduplicated alert
lifecycle and maintenance windows, bounded capacity snapshots/aggregates, lightweight incidents and
a top-level Operations workspace. Live GPU Node evidence proved alert fire/recovery, acknowledgement,
incidents, real SLO evaluation, bounded capacity trends and a mixed-capability soak while production
ExampleRAG/ExampleVision state remained unchanged. See `docs/quality/M14_VERIFICATION.md` and ADR-0038–0040.

## M15 — Backup, Restore & Disaster Recovery

Deliver:

- versioned backup policy for PostgreSQL, configuration and retained evidence;
- encrypted, integrity-checked backup artifacts without runtime/project secrets;
- clean restore into an isolated environment;
- point-in-time and last-known-good recovery procedures;
- measured RPO/RTO and disaster-recovery rehearsal;
- dependency-safe recovery ordering for control plane, nodes and project integrations.

**Status: PASS WITH DOCUMENTED DR LIMITATIONS (2026-08-27).** M15 classifies every persisted state
source, versions the recovery policy, makes `BackupSet` immutable and verification the gate for
restore eligibility, encrypts control-plane backups with AES-256-GCM, and adds first-class restore
plans with a durable phase journal, bounded semantic fingerprints, exactly-once reconciliation and a
`READY` gate that refuses to pass while stale current truth survives. Eight live disaster rehearsals
proved database loss, corrupt backup, artifact loss, node credential loss, control-plane rebuild,
in-flight lifecycle and migration state and observability history, with a measured 9.68 s RTO and a
measured 714 s RPO. Point-in-time recovery is explicitly `NOT_SUPPORTED`, and the ExampleRAG/ExampleVision
production smokes could not be re-executed because those stacks were not running. See
`docs/quality/M15_VERIFICATION.md` and ADR-0041–0043.

## M16 — Chaos, Soak & Security Release Gate

The last technical hardening gate before v1 packaging. Validate the whole M0–M15 platform under
sustained load, concurrency, restart storms, worker and node faults, database and Redis
interruptions, resource pressure, credential attacks and hostile input, and harden the release
posture.

The original M16 scope, initial project integrations, was delivered incrementally instead: ExampleRAG
in M5–M7 and M13, ExampleVision in M9–M11, ExampleOps in M11. No integration bypasses ModelForge for a
production-managed capability. A Portfolio Assistant integration was never justified and is not
planned for v1.

**Status: PASS WITH DOCUMENTED RELEASE LIMITATIONS (2026-08-27).** M16 adds fifteen executable
platform invariants, a bounded chaos harness whose faults are injected only from outside the
product, concurrency and credential adversarial suites, an API fuzzing suite, a mixed-workload soak,
recovery under fault, and a supply-chain gate with a CycloneDX SBOM and image provenance. Six real
defects were found and fixed with regression tests, the most serious being the control-plane
database published on every interface behind a development password. See
`docs/quality/M16_VERIFICATION.md` and ADR-0044–0046.

## M17 — Packaging, Upgrade, Documentation & v1.0 Release

The final milestone. Require:

- clean installation from nothing on a fresh host;
- upgrade path and bootstrap;
- production deployment packaging;
- rollback rehearsal against a packaged release;
- complete operator documentation;
- release notes and a compatibility matrix;
- `v1.0.0`.

The security boundary negative tests, GPU recovery tests, queue and priority tests, sustained soak
and backup/restore validation this milestone originally listed were delivered in M14–M16; M17
consumes that evidence rather than repeating it.

**Status: PASS (2026-08-27).** Clean installation, upgrade/bootstrap, production Compose
packaging, packaged rollback rehearsal, operator documentation, release notes, compatibility
matrix and the `v1.0.0` release were completed and verified. The retained evidence also closes the
earlier managed-validation false-positive and bounded-memory/readiness investigations. Evidence:
`docs/quality/M17_VERIFICATION.md`.

## After v1.0 — v1.x

v1.0.0 is the platform release. Post-v1 milestones must preserve the production architecture and
are justified only when they deliver a coherent product capability rather than reopen completed
release gates.

## M18 — UX, Information Architecture & Premium Console Experience

Deliver a production-grade operator experience without changing the capability-first API or domain
model:

- a live command center built only from backend-authoritative evidence;
- a domain-oriented information architecture with stable route compatibility;
- a refined light/dark design system and reusable interaction vocabulary;
- quick jump, evidence timelines, split-pane registry detail and guarded destructive actions;
- keyboard, screen-reader, reduced-motion and narrow-screen parity;
- browser-based visual acceptance across key routes, themes and responsive breakpoints.

The private Stitch `ModelForge M18` system and generated desktop, mobile and Registry flows are the
design contract. Production React and CSS must remain typed, dependency-light and compatible with
the existing Vite stack. See `docs/product/M18_CONSOLE_EXPERIENCE.md`.

**Status: PASS (2026-08-29; remediation re-verified before v1.2.0).** All 13 canonical routes render
backend-authoritative state with zero console errors and no horizontal overflow from 1440 px down to
an emulated 390 px mobile viewport. Quick jump, the modal mobile drawer, tab roving, the skip link,
reduced-motion and forced-colors support were exercised in a browser, not asserted. The admin-token
boundary loads protected aggregates and provably persists nothing. The registry destructive guard
shows identity, dependency posture and preflight verdict, and keeps its confirm control disabled
until explicit acknowledgement. The three acceptance findings were fixed: all six tablists now use
the shared ARIA tab/panel pattern, residency unload uses the shared safety dialog, and all four
operator-key boundaries use labelled forms with stable identifiers. Populated telemetry states were
not visually accepted in the disposable browser stack because no compute node participated; live
production telemetry was subsequently accepted during the v1.2.1 release verification. Evidence:
`docs/quality/M18_VERIFICATION.md` and `docs/quality/V1_2_1_RELEASE_VERIFICATION.md`. The milestone
shipped as `v1.2.0` on 2026-08-29.

### v1.1 — new capabilities

- VLM capability contract and deployment path
- Assistant capability (general and vision)
- Text-to-speech

### v1.x — project and operational work

- First-class audited compute-node decommission with fail-closed preview/execute, terminal
  tombstones, credential revocation and provenance retention (**implemented 2026-08-28**)
- OCR production candidate: no model has passed evaluation yet
- ASR natural-speech validation against real recordings
- ExampleVision Vision owner-photo validation
- ExampleRAG production migration off the external `nomic-embed-text` deployment (**re-evaluated
  2026-09-01; connectivity fixed, but promotion remains blocked by two critical retrieval
  regressions; the production alias and vector space were not changed**)
- Console workspaces for Model Lab and Benchmarks
- Additional compute nodes
- Point-in-time recovery, if continuous WAL archiving is wanted
- A multi-hour soak to extend the bounded memory characterisation
