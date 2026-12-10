# ModelForge RC Product Contract

Scope amendment, 2026-09-09: the [central model hub contract](CENTRAL_MODEL_HUB_SCOPE.md)
takes precedence where this original contract implies a broad model-testing product.
Testing supports targeted replacement of chosen project models. Existing security,
provenance, migration and release-evidence requirements remain in force.

Status: authoritative scope contract for the `v1.3.0-rc.1` productization program

Baseline audited: `master` at `03cf258e0e479401ee79a737b2962aea42949f33`

Historical stable production baseline: `v1.2.1` at `efc80a363fc8d1b375a3bfb265d2cc301921d717`

The stable release's validated build source is
`0b726af49e9582c91155f8690421f4e13f4b2577`; its tree was proven identical to the canonical merge
before the annotated tag was created. Production reports schema `20260828_0022` and Node Agent
protocol `1`. These are the original audit facts, not claims that the RC requirements below are
already implemented. The retained [2026-09-07 read-only review](../quality/READINESS_REVIEW_2026-09-07.md)
supersedes the deployed baseline with `v1.2.2`, source
`a8d493b3f352ce6b7cc8a7a07e85453c6072b6bc`, schema `20260830_0024`, protocol `1`.
Preserve v1.2.1 as the required upgrade-qualification floor. The
[execution roadmap](RC_EXECUTION_ROADMAP.md) separates this production fingerprint from the
newer implementation source; no RC work may change the deployed baseline implicitly.

This document defines what ModelForge must be able to claim at the first 1.3 release candidate. It
is deliberately narrower than every conceivable ModelOps feature and stronger than a collection of
working API routes. The issue-level source of truth is `docs/quality/RC_GAP_MATRIX.md`.

## Product definition

ModelForge is a self-hosted, capability-first ModelOps control plane for local AI workloads. It
governs model supply, immutable provenance, compatibility, evaluation, GPU placement, deployment,
project access, lifecycle, migration, operational evidence, backup and recovery. It is not a chat
application, a public model server, a generic secret vault or an Ollama wrapper.

Applications bind to versioned capabilities such as `rag.embedding@1`; they never bind to model
paths, GPU identifiers, runtime implementation details or compute nodes. ModelForge owns the route
from a capability request through policy, scheduler, deployment and private runtime worker.

## Intended operators and identities

The RC supports four effective identity classes:

| Identity | Contract |
| --- | --- |
| Viewer | Authenticated read-only access to non-secret platform, project and evidence views. |
| Operator | Viewer access plus bounded day-to-day operations, previews and non-policy mutations. |
| Administrator | Security, identity, configuration, release, destructive lifecycle and recovery authority. |
| Service identity | Project-, node- or automation-scoped machine credential; never an interactive Console session. |

One local administrator remains a supported installation shape. The shared
`X-ModelForge-Admin-Token` API contract remains backward compatible for automation during the RC,
but it maps to an attributable administrator principal and is not stored persistently by the
browser. Interactive sessions expose the current identity, role, expiry, logout and forbidden
states. OIDC/Authentik is the preferred interactive provider when it can be integrated without
coupling service credentials to browser sessions. A complete enterprise IAM or tenant model is not
part of this RC.

## Supported deployment model

The supported production topology is Docker Compose on one trusted control-plane host:

- API and Console;
- PostgreSQL 16 or newer as the only production database;
- Redis 7 or newer for bounded ephemeral coordination;
- one or more outbound Node Agents;
- private Runtime Workers behind the ModelForge gateway;
- persistent, explicitly mounted storage for authoritative state and artifacts.

SQLite remains test-only. Kubernetes, public Runtime Workers, cloud inference fallback and an
active/active control plane are unsupported. HTTP may be used in an explicitly trusted private lab;
the release image must support an intentional same-origin or explicitly configured API origin and
must never silently compile `localhost:8000` into a non-local image.

The implementation is optimized and qualified first for one local NVIDIA GPU. Database, identity,
scheduler and protocol boundaries must continue to permit future multi-node and multi-accelerator
operation without making that broader topology an RC support claim.

## Stable-production isolation

The bounded password hotfix subsequently updated API/web to v1.2.3 (source `be94ff2`,
schema `20260830_0024`) on 2026-09-09. This is the current observed API/web baseline;
it is not a qualification of the complete RC source or a new four-image stable release.
RC work must not automatically deploy from `master` and must not change production schema,
bindings, credentials, model state, node identity or GPU workloads. The RC stack uses a distinct
Compose project, database, Redis, volumes, ports, secrets and, if real GPU work is required, a
disposable non-production Node Agent identity. Existing unmanaged GPU workloads are observe-only.
That identity has its own persisted state and credential, is marked `production_eligible=false` and
`role=validation-canary`, and is canonically decommissioned after qualification.

Every tranche follows this path:

```text
safe branch -> local verification -> browser verification where applicable
            -> protected PR -> managed validation on exact head -> controlled merge
```

No code tranche may proceed until the automatic production deployment trigger is removed from
ordinary `master` pushes. A stable deployment remains an explicit, version-pinned operator action.

## Immutable domain contract

The following are release invariants:

1. `Model`, `ModelRevision`, `ModelArtifact`, `RuntimeProfile` and `Deployment` remain distinct.
2. Approved upstream revisions, artifact digests, evaluation suite revisions and benchmark evidence
   are immutable.
3. Downloaded repositories are untrusted until bounded supply-chain checks complete.
4. `trust_remote_code=false` is the default. Exceptions are explicit, audited and lab-only unless
   separately approved.
5. Every production promotion cites local validation and benchmark evidence and has a rollback
   target.
6. Every upgrade is classified as `transparent`, `behavioral`, `requires_reindex` or
   `schema_breaking`.
7. An embedding-space change never reuses incompatible vectors based only on equal dimensions.
8. Runtime Workers are private execution components, not consumer endpoints.
9. Scheduler decisions use observed capacity and preserve unknown state; they never manufacture
   headroom or health.
10. Every benchmark run retains inputs or immutable references, environment, runtime, hardware,
    candidate, metrics, failures and correlation/provenance identity.

## Primary product workflows

A technically capable operator must be able to complete these workflows without database edits or
reverse-engineering internal files:

1. install, configure and start an empty control plane;
2. authenticate, understand health and run a safe self-check;
3. enroll, diagnose, disable and safely decommission a node;
4. discover an upstream model, pin an exact revision, inspect risk/license, acquire into quarantine,
   verify and promote the artifact;
5. create or select a runtime profile, prove compatibility and form a deployment candidate;
6. create and inspect a capability, evaluate a candidate, preview impact and deploy or roll back;
7. understand GPU accounting, scheduler admission, leases, residency and queued work;
8. create a project, bind capabilities, issue a scoped credential, generate integration material,
   run connectivity/inference tests and rotate or revoke that credential;
9. benchmark and compare stable versus candidate using persisted, non-fabricated evidence;
10. plan and control lifecycle or embedding migration with explicit project and rollback impact;
11. configure, verify and retain backups; preview and execute a compatible restore;
12. investigate alerts and audit history, plan an update and follow typed troubleshooting guidance.

A feature is complete only when its applicable API, authorization, audit, UI, loading/empty/error
states, documentation, tests and browser evidence are complete.

## Configuration contract

The RC has one typed configuration registry. Every setting exposes a stable key, display name,
description, category, data type, default, effective value, source, scope, validation rules,
sensitivity, editability, application mode and rollback semantics.

Precedence is deterministic and lowest-to-highest:

```text
product default
< deployment file
< environment or mounted configuration
< operator-managed safe override
```

There is one effective value and one reported source. Unknown duplicate sources are rejected rather
than resolved implicitly. Operator-managed changes use validate -> diff/impact preview -> explicit
apply -> audit. The preview reports affected components, disruption, reload/restart or maintenance
requirements, and rollback. The API must never report a value as applied before its target component
has actually accepted it.

Secrets are write-only slots, not ordinary settings. A read can expose configured state, consumer,
health and rotation metadata but never plaintext. Set, rotate, test and revoke operations are
authorized, audited and one-time-reveal where necessary. Secrets never enter browser persistence,
URLs, logs, audit payloads, Git, config exports or release artifacts.

Configuration export contains non-secret values, secret-slot references and product/schema
compatibility metadata. Import is previewed and compatibility-checked before any mutation.

## Project onboarding and developer contract

A project has a stable identity, slug, owner/description, environment, labels, production
eligibility and versioned capability requirements. Its binding view shows the resolved deployment
and channel, compatibility, credential state, last use and health without exposing implementation
paths.

The guided onboarding state machine is:

```text
project -> requirements -> bindings -> credential -> generated config
        -> connectivity check -> capability check -> ready
```

Credential plaintext is returned once. Rotation has an overlap/revocation policy; revoke uses a
typed safety confirmation. Copyable environment, curl, Python and TypeScript examples reference a
token file or placeholder, never an embedded live secret.

Official lightweight Python and TypeScript clients are RC artifacts. They provide capability
invocation, health and project-aware configuration, preserve typed error codes and correlation IDs,
apply explicit timeouts, and retry only operations proven safe and idempotent. They do not choose
models, nodes or scheduling policy for the consumer.

## Console experience contract

Capabilities are the primary navigation and identity abstraction; models are implementation
evidence. The Console provides coherent workspaces for configuration, projects, capability catalog,
model supply, Model Lab, benchmarks/comparison, lifecycle/migrations, nodes/scheduler, operations,
backup/recovery, updates, audit, notifications and self-check.

The visual system is calm, dense, accessible and operationally purposeful. Important entities use a
consistent human name, typed status, technical ID, copy action, evidence and contextual actions.
Tables, drawers, dialogs, toasts, focus behavior, reduced motion, freshness, empty/loading/error
states and responsive alternatives belong to the shared design system.

Browser acceptance covers every route in dark and light themes at 1440, 1280, 1024, 768 and 390 CSS
pixels. The release gate is zero Console errors/warnings, horizontal overflow and duplicate DOM IDs,
with keyboard operation, visible focus, semantic labels and no color-only status.

## Security and audit contract

Every route belongs to an explicit public, viewer, operator, administrator, project-service or
node-agent policy. Adding a mutating route without a declared policy fails tests. Public access is
limited to the intentionally documented liveness/version surface and one-time enrollment exchange.
Capability and node credentials cannot be confused with operator credentials.

Browser and API authorization fail closed. CORS is an allowlist, CSP is intentionally constrained,
and browser-session authentication has CSRF protection appropriate to its transport. API and supply
paths are reviewed for injection. Acquisitions defend against SSRF, path traversal, unsafe archive
extraction and unsafe deserialization. Dependency and image gates include pip audit, npm audit,
Gitleaks and Trivy, with explicit time-bounded accepted risk only when no fix exists.

Audit events contain attributable principal, action, resource, outcome, timestamp and request
correlation ID, but no secrets. Sequence, previous hash and event hash are recomputed during
integrity verification. Filtering by actor/action/resource/time/outcome/correlation ID and a useful
detail timeline are part of the product surface.

## Release, upgrade and recovery contract

`v1.3.0-rc.1` is an RC-channel prerelease, not a stable replacement. Its expected compatibility
floor is PostgreSQL 16+ and Node Agent protocol 1. The schema version is the actual resulting
Alembic head, never a value chosen in advance.

The validated-head promotion model remains mandatory:

```text
managed validation on exact PR head
+ proven identical merge tree
+ artifacts built from validated source
+ OCI revision labels match that source
+ annotated tag on canonical merge
```

API, Web, Node Agent and Runtime Worker are first-class release images. The release also contains an
installable archive, release manifest, SHA256SUMS, CycloneDX SBOM, image provenance, release notes,
Compose projections and every script/source file referenced by those projections. Image tags are
immutable for a release.

Qualification proves both a clean install from empty PostgreSQL and a direct upgrade from
production-shaped `v1.2.1` state. Before migration, a verified backup and state fingerprints are
captured. If schema changes prevent a mechanical downgrade, rollback means measured recovery from
that backup; documentation must not claim otherwise. RTO and practical RPO are recorded.

Every individual RC migration proves upgrade, downgrade where mechanically supported, recovery from
the pre-migration backup and compatibility with production-shaped existing data before its feature
PR can merge. The final aggregate rehearsal does not replace that per-migration evidence.

## RC acceptance gates

The release candidate may be tagged only when all of these are true:

- `RC BLOCKER` count is zero, critical findings are zero and no high release blocker remains;
- every non-`POST-RC` ledger row is `VERIFIED`; lowering a finding's classification cannot bypass
  this gate;
- local and managed lint, type, unit, integration, contract, negative and migration gates pass;
- security/dependency gates and image/SBOM/provenance checks pass or have explicit non-blocking risk;
- all twelve end-to-end journeys have retained browser/API evidence;
- every selected project/capability declared production-supported in the RC support manifest
  passes real gateway certification and applicable project quality checks, without unsafe
  production promotion or reindexing; existing production integrations cannot be silently
  excluded to pass. Missing fixtures block the affected support claim, not unused families;
- the [current integration support scope](../quality/RC_SUPPORTED_INTEGRATIONS_2026-09-24.md)
  names ExampleRAG and the ExampleVision vision shadow path as RC certification obligations while
  withholding any new production-serving claim until exact-candidate evidence exists;
- the isolated RC stack passes failure injection and a representative soak of at least 60 minutes
  without unexplained resource/error growth;
- clean install, `v1.2.1` upgrade rehearsal and recovery rehearsal pass;
- every Console route passes responsive, both-theme visual and accessibility acceptance;
- release artifacts are reproducible from the validated source and the Gitea release is marked
  prerelease;
- the evolved `release_image_acceptance.py` gate proves the Web image has its intentional API origin
  and contains no `localhost:8000` fallback for the non-local RC target;
- production `v1.2.1` remains unchanged unless a later explicit promotion gate authorizes change.

## Delivery tranches

| Tranche | Coherent outcome |
| --- | --- |
| RC-00 | Freeze production delivery; close route-policy and audit-integrity blockers; make security validation real. |
| RC-01 | Typed configuration, principal/session foundation, self-check and release identity. |
| RC-02 | Project onboarding, credential lifecycle, snippets and official clients. |
| RC-03 | Model Lab, bounded benchmarks and stable-versus-candidate comparison. |
| RC-04 | Capability, lifecycle, node, scheduler, operations, recovery, update, audit and notification workflows. |
| RC-05 | Stitch-assisted design-system and full responsive/accessibility refinement. |
| RC-06 | Focused threat review, OIDC decision/integration, API consistency and dependency/image gates. |
| RC-07 | Isolated RC stack and real ExampleRAG/ExampleVision consumer certification. |
| RC-08 | Twelve journeys, races, failure injection, soak, clean install, upgrade/recovery and release provenance. |

Security work is ordered by risk, not by tranche number: the discovered mutation boundary and audit
integrity defects are RC-00 work even though the broader security review completes in RC-06.

## Explicit post-RC scope

The following are deferred only while they do not undermine the contracts above:

- Kubernetes or another orchestrator;
- active/active or geographically distributed control planes;
- general-purpose multi-tenant billing, quota and delegation;
- a large SDK framework or automatic client code generation for every language;
- more notification providers than the first extensible webhook/email mechanism;
- automatic production upgrades or autonomous model promotion;
- arbitrary remote model code execution;
- broad non-NVIDIA accelerator qualification;
- performance claims for multi-GPU or multi-node placement beyond bounded architecture tests;
- stable promotion of `v1.3.0`; that requires a separate decision after RC soak and acceptance.
- point-in-time PostgreSQL recovery; the RC supports verified encrypted snapshot restore and records
  this limitation until WAL archival/PITR is designed and qualified.

An item cannot be moved here merely because it is difficult. Any deferral must be recorded in the
gap matrix with evidence that it is non-blocking for the supported RC topology and workflows.
