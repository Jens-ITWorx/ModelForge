# UX Blueprint

## Product principle

ModelForge is a model-management product for projects, not a direct projection of the internal
ModelOps domain model. Daily users should reason about:

- projects;
- AI tasks;
- active models;
- updates and replacement candidates;
- concrete attention items;
- storage and cleanup.

Capability contracts, deployments, artifact sets, evaluation runs, lifecycle plans, migration
plans and immutable evidence remain authoritative, but are progressively disclosed rather than
used as the main navigation model.

## Primary navigation

The permanent sidebar contains exactly five destinations:

1. **Overzicht**
2. **Projecten**
3. **Modellen**
4. **Updates**
5. **Geavanceerd**

Technical workspaces remain available through **Geavanceerd**, stable deep links and the command
palette. Hiding them from the permanent sidebar does not remove their routes or weaken their
approval/evidence boundaries.

## Overview

The overview starts with a global search over projects, models, open model-change cases and
product functions. It then shows only decision-relevant information:

- project count and health;
- registered models;
- new update notices;
- open model changes;
- concrete attention items;
- recent project/model activity.

Hardware, scheduler, deployment and other platform details are secondary disclosures. A healthy
system explicitly says that no action is needed instead of presenting a wall of green telemetry.

A fresh installation offers **Nieuw project** / **Eerste project instellen** as the primary action.

## Project detail

The project is the main daily-management object.

A project detail shows:

- environment and project health;
- AI tasks in plain language, backed by versioned capability bindings;
- the exact currently serving model identity;
- why that model is used;
- actionable blockers translated to user language;
- recent activity;
- application credential health;
- an optional open model-change case per stable project task.

Technical binding IDs, deployment IDs, hashes and provenance remain available under explicit
technical details.

### Project onboarding

The guided project flow is:

1. project data;
2. AI task/capability;
3. resolved stable serving model, or an explicit incomplete state if none exists;
4. project-scoped application credential with one-time secret reveal;
5. gateway connectivity check;
6. completion summary.

The wizard never invents a model or marks a project healthy when compute, storage, deployment or
credential evidence is missing.

## Model library

The model library is organized around usage and decisions instead of raw lifecycle enums.

Saved views:

- all models;
- production models;
- updates available;
- problems;
- unused models;
- safely cleanable models;
- candidates.

For each model, show before technical metadata:

- user-facing usage status;
- local storage size;
- last project use;
- projects using the model;
- update availability;
- open replacement cases;
- safe cleanup eligibility.

Model families may be grouped without collapsing exact immutable revisions or artifacts. Reverse
model-to-project links must use real project keys, never name-derived slugs.

Deletion remains server-side dependency checked. A user-facing “safe to clean up” state is only a
projection of authoritative deletion evidence; the destructive request is checked again on the
server.

## Updates and discovery

An update notice is not a recommendation and never changes production by itself.

The guided candidate flow is:

1. search or select an update;
2. resolve the exact immutable upstream revision;
3. review available license/security/hardware evidence and storage impact;
4. prepare and explicitly approve a download plan;
5. download into the existing quarantine/acquisition flow;
6. continue to Model Lab for non-production preparation/testing.

Popularity metadata such as downloads or likes is secondary context and is never displayed as
quality evidence.

## Model-change case

A model change is one durable, project-scoped user case. It references existing authoritative
objects instead of duplicating their truth.

Progress vocabulary:

1. candidate;
2. source check;
3. download;
4. test;
5. comparison;
6. impact and migration;
7. activation;
8. post-activation verification.

The case stores references to the exact current deployment, candidate identity/deployment,
optional discovery assessment, download plan/job, selected comparison, migration plan and
lifecycle plan. It does **not** execute those subsystems itself.

Safety rules:

- exactly one open case per stable project binding;
- stale case versions fail before mutation;
- current production deployment cannot be reused as the candidate;
- comparison evidence must match the exact project binding and current/candidate pair;
- discovery evidence must match the exact immutable candidate revision;
- migration and lifecycle evidence must belong to the same project/change target;
- download or comparison completion alone never performs a production cutover;
- rollback remains owned by the controlled lifecycle path.

A direct `#/changes/<id>` link must resolve only to its exact project task. It must never render the
same change on unrelated task cards.

## Model Lab and evaluation

Model Lab remains a non-production safety boundary. The simple project flow may deep-link into it,
but Lab continues to require explicit target identity, compatibility and execution evidence.

Evaluation must compare current and candidate using project-specific evidence. The primary result
should be understandable as a decision (for example: meaningful improvement, negligible benefit,
regression or insufficient evidence) while exact metrics, cases and provenance remain inspectable.

A favorable comparison is evidence, not permission to promote.

## Activation, migration and rollback

The simple UX may offer actions such as **Veilig activeren**, **Herindexering voorbereiden** or
**Terugrollen**, but execution remains delegated to the existing lifecycle and migration engines.

Before activation the UI should expose:

- affected projects;
- application-change requirement;
- migration/reindex requirement;
- expected interruption;
- rollback availability;
- blockers.

Embedding-space changes never silently reuse incompatible vectors, even when dimensions happen to
match.

## Advanced hub

The advanced hub groups technical workspaces such as:

- model routing and capability contracts;
- runtime and compatibility;
- Model Lab;
- comparisons and technical recommendations;
- rollout/rollback;
- migrations/reindexing;
- hardware;
- operations;
- recovery;
- configuration.

These are tools for deliberate technical work, troubleshooting and evidence inspection rather than
normal daily navigation.

## Accessibility and responsive behavior

- status must never rely on color alone;
- destructive actions require explicit text and confirmation;
- technical identifiers remain copyable but secondary;
- global/deep-link navigation is keyboard accessible;
- dense desktop split views collapse to one-column flows on smaller screens;
- dialogs and drawers preserve focus and use semantic labels;
- empty/loading/error/incomplete states must explain the next safe action.
