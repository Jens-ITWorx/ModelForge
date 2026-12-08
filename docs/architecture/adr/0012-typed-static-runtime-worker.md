# ADR-0012: Typed static runtime worker boundary

Status: accepted (M4)

## Decision

Run heavy ML dependencies in a separately built, static Compose worker. It polls outbound with a
node credential, accepts only the `runtime.probe.v1` schema, mounts exact artifacts read-only and
uses a child process per probe. Do not expose Docker, shell, SSH, generic Python or public runtime
control surfaces.

## Consequences

Runtime images are larger but independently pinned. Node Agent remains lightweight. Adding an
adapter requires a typed implementation and image revision; remote payloads cannot invent launches.
