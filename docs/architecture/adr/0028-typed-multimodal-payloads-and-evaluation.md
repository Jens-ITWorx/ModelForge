# ADR 0028: Typed multimodal payloads and evaluation families

- Status: accepted
- Date: 2026-08-26

## Context

Embedding-only text contracts cannot safely represent images, documents or audio. Reusing one generic score would also make unlike capability quality incomparable and encourage accidental promotion.

## Decision

Each modality receives a versioned capability contract, bounded input/output models, a specialized offline runtime adapter where needed, and its own typed evaluation family. Binary content crosses the gateway only through a transient payload store and never becomes durable control-plane content. Visual embedding spaces include preprocessing identity. Resource-class labels are advisory; measured byte envelopes drive admission.

## Consequences

Consumers remain model-agnostic and workers remain inaccessible. A new capability requires explicit validation and evaluation work, but it can be added without redesigning the gateway, scheduler, provenance model or advisor. Cross-family scores and silent visual-vector reuse are rejected by construction.
