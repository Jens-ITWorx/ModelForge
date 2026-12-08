# ADR-0018 — Embedding-space identity is independent of dimension

Status: accepted (M5)

Embedding identity hashes exact artifacts, runtime profile and capability contract. Equal vector
dimension is insufficient evidence of compatibility. Every identity change is `requires_reindex`
and is exposed in native responses.

