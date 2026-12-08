# ADR-0035: Typed migration adapters and immutable plans

## Status

Accepted in M13 on 2026-08-26.

## Decision

ModelForge stores immutable, evidence-bound migration intent and accepts results only for a closed,
fingerprinted adapter operation set. Project data planes implement concrete transformations. No plan
contains executable SQL, shell or Python.

## Consequences

Adding a backend requires trusted adapter code and tests. Core stays storage-neutral, source/target
semantics remain reproducible and capability clients cannot obtain migration authority.
