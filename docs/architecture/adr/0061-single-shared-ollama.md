# ADR 0061: One shared Ollama runtime for the operations assistant

## Status

Accepted on 2026-10-23 by the owner. Amends the runtime boundary of
[ADR 0060](0060-governed-operations-assistant.md).

## Context

ADR 0060 qualified the `assistant.ops` capability on a dedicated, private Ollama container
(`modelforge-ollama`): no published port, internal network, read-only model store and one loaded
model. GPU Node also runs the host's general Ollama (`ollama`), which Portfolio, ExampleRAG and other
tools use. Both engines shared one 16 GiB GPU without knowing about each other, so loads of one
could time out while the other held VRAM. The owner decided that the host runs exactly one Ollama
and that ModelForge decides which approved model it loads for its capabilities.

## Decision

The runtime worker uses the host's single shared Ollama (`http://ollama:11434`), reached over a
dedicated Docker network that only the worker and that Ollama join
(`docker-compose.shared-ollama.yml`). The private `modelforge-ollama` service is removed.

The approved model stays identified only by its digest-named alias
`modelforge-<manifest_digest>:approved`, imported into the shared Ollama without changing the
manifest. The adapter:

- verifies the runtime version and the alias' manifest digest before every load and request, so a
  replaced, re-pulled or deleted model fails closed;
- requires only that its own alias is not resident before it claims residency; models of other
  applications may be loaded beside it;
- reclaims and unloads only its own alias, never another application's model;
- loads with a bounded `keep_alive` (30 minutes) instead of `-1`: longer than ModelForge's own
  15-minute idle retention, so ModelForge's explicit unload remains the normal path, while a lost
  worker can no longer pin the GPU indefinitely.

The shared Ollama is pinned to an exact image version and excluded from automatic image updates,
because a qualified RuntimeEnvironment records that exact version.

## Consequences

- The isolation of ADR 0060 no longer holds: the model store is the shared, writable store and the
  shared Ollama exposes its management routes on the host network. Integrity rests on the
  fail-closed digest and version checks, not on a read-only store.
- Qualification and production evidence of the previous private runtime do not carry over. The
  shared runtime is registered as a new RuntimeEnvironment and qualified with the same probe,
  evaluation and approval gates.
- Probe reclamation is measured on the whole GPU. Other applications loading models during a probe
  can make it fail; the probe is then repeated on a quiet GPU, it is never relaxed.
- An Ollama version change requires a new RuntimeEnvironment and requalification.
