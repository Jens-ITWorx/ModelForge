# Selected model replacement: governed user flow

The platform serves project AI tasks behind stable capability endpoints. A notice, download,
benchmark or successful comparison never changes production on its own.

The project-first Console adds one persistent **model-change case** as the user-facing shell around
the existing acquisition, Lab, comparison, migration and lifecycle engines. The case does not
replace those engines and does not create a second control plane.

## User case and authoritative evidence

Each open case belongs to exactly one active stable `ProjectBinding` and records the current
production deployment at case creation. It may then reference:

- candidate model, exact immutable revision and artifact set;
- discovery assessment;
- download plan and artifact job;
- non-production candidate deployment;
- selected project comparison;
- migration plan;
- lifecycle promotion plan.

The case status is a user projection of those authoritative objects. Merely clicking a UI action
cannot manufacture test, comparison, migration or activation evidence.

Concurrency is fenced with a monotonically increasing case version. Only one open case may exist
for one stable project binding.

## 1. Candidate and acquisition

The user starts from the project task and chooses **Model vervangen**. Search/update review resolves
an exact upstream revision before download. Download remains governed by the existing acquisition
plan, explicit approval, quarantine and artifact job flow.

Required invariants:

- current production deployment cannot be linked as the candidate;
- candidate model/revision/artifact identities must form one valid lineage;
- discovery assessment, when linked, must match the exact immutable revision;
- a download plan/job must belong to the same candidate artifact set;
- download completion does not create a production deployment or alter routing.

After local acquisition, the case routes the user into Model Lab for non-production preparation and
testing.

## 2. Project-specific comparison

The existing selected-comparison engine remains authoritative for current-versus-candidate
evidence. A comparison can only be attached to a model-change case when all three identities match:

1. the same `ProjectBinding`;
2. the exact current deployment captured by the case;
3. the exact candidate deployment linked to the case.

Comparison completion alone is not a promotion gate. It can advance the user flow to impact review,
but route mutation still requires lifecycle approval and all existing production evidence.

The UI should summarize the result in user language while keeping raw metrics, per-case evidence,
request IDs and provenance available under technical details.

## 3. Impact and migration

Replacement impact is derived from the existing replacement preview, migration plan and lifecycle
plan. The user-facing case exposes:

- affected projects;
- whether application changes are required;
- whether reindex/migration is required;
- expected interruption;
- rollback availability;
- blockers.

A changed embedding-space identity remains `requires_reindex` even when dimensions match. Existing
vectors are never silently reused.

Migration evidence must belong to the same project binding and target the candidate embedding
space. Missing consumer cutover evidence remains a production blocker.

## 4. Approved serving transition

Production activation continues through the existing lifecycle approval and immutable promotion
plan. The model-change case may reference the lifecycle plan, but it never bypasses:

- exact current/candidate deployment identities;
- production approval;
- route generation fencing;
- completed comparison evidence;
- affected stable project bindings;
- canary/health gates;
- rollback target retention.

Commit of the actual stable route and lifecycle state remains owned by the lifecycle engine. Retry
and rollback semantics remain generation-safe and idempotent.

## 5. Post-activation verification and rollback

A case becomes **active** only when authoritative routing/lifecycle evidence says the candidate is
active. It becomes **checked** only after a successful project request is observed against the new
stable deployment after activation.

Rollback remains a lifecycle operation. A user-facing rollback action must route into that governed
path and must not directly mutate deployment or project-binding records.

## 6. Direct links and project isolation

The Console supports durable links such as `#/changes/<id>`. Resolving such a link must bind the
case to its exact project task. The same change ID must never render on another AI-task card or
another project.

Reverse model-to-project navigation must use persisted project keys rather than slugs derived from
display names.

## 7. Release qualification

Source merge and fixture tests do not by themselves establish production release readiness. The
normal ModelForge release contract still applies, including managed validation, schema/upgrade
checks, restoration evidence, image/security qualification and the annotated stable tag required by
the production deployment workflow.
