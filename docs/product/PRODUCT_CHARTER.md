# Product Charter

## Product name

**ITWorx ModelForge** — Local AI Model Operations & GPU Control Plane.

## Problem

A local AI estate quickly becomes hard to govern: model files accumulate, revisions and quantizations diverge, project dependencies become implicit, GPU memory is finite, upstream model quality changes rapidly, and upgrades can silently invalidate persistent vectors or behavior.

## Product outcome

One control plane that can answer:

- what is installed;
- where it came from;
- why it exists;
- how it is configured;
- who depends on it;
- what it costs in local resources;
- how well it performs on relevant workloads;
- whether a better candidate exists;
- what migration an upgrade requires;
- how to promote and roll back safely.

## Primary operator

A technically capable owner/operator of a private home-lab AI environment who wants strong observability and lifecycle control without enterprise-cluster complexity.

## Primary consumers

Internal ITWorx projects using capability-based APIs.

Initial integration targets:

- ExampleRAG
- ExampleVision
- ExampleOps
- Portfolio Assistant where useful

## In scope

- local model inventory and provenance;
- Hugging Face discovery/acquisition;
- artifact security and license gating;
- GPU/resource awareness;
- runtime adapters;
- capability routing;
- project dependency mapping;
- model lab and experiments;
- local/project benchmarks;
- upgrade recommendations;
- controlled promotion, migration and rollback;
- storage lifecycle;
- observability and audit.

## Out of scope for initial product

- large-scale model training;
- Kubernetes;
- public multi-tenant model hosting;
- generic consumer chat product;
- automatic unreviewed production upgrades;
- hidden fallback to paid/cloud inference;
- trying to abstract every ML runtime before a real use case exists.

## Success criteria

ModelForge succeeds when adding or replacing a local AI model becomes a controlled, evidence-backed lifecycle operation rather than an ad-hoc manual change inside each consuming project.
