# ITWorx ModelForge

**Self-hosted ModelOps for stable application capabilities.**

ModelForge gives applications a stable interface such as `rag.embedding@1`. It records the approved model revision, selects eligible compute, and keeps the evidence operators need to review and roll back a deployment.

![ModelForge overview showing a local demo node, model and project status](docs/screenshots/overview-demo.webp)

## Console tour

- **Overview:** review project recommendations, pending work and compute capacity.
- **Model library:** compare registered models and inspect verification and lifecycle details.
- **Compute nodes:** inspect a node's inventory, telemetry and eligibility before planning placements.

| Model library | Compute nodes |
| --- | --- |
| [![ModelForge model library showing two fictional model records](docs/screenshots/library-demo.webp)](docs/screenshots/library-demo.webp) | [![ModelForge showing a fictional compute node with its GPU and agent status](docs/screenshots/compute-demo.webp)](docs/screenshots/compute-demo.webp) |

The captures show the `1.3.0-rc.1` web interface at revision `a4b46e9` with synthetic API responses. The interface uses Dutch labels. See the [mobile overview](docs/screenshots/mobile-demo.webp), [image provenance](docs/screenshots/README.md) and [publication guide](docs/PUBLICATION.md).

## What you get

- A web console for models, hardware, capabilities, deployments, incidents and recovery.
- A FastAPI control plane with capability-scoped service credentials.
- Outbound-only node agents: compute nodes connect to the control plane and need no inbound agent port.
- Quarantined model acquisition with immutable revisions, SHA-256 evidence and static inspection.
- GPU-aware placement, leases, load-on-demand residency and typed runtime workers.
- Approval-gated promotion, canary and rollback workflows with an append-only audit chain.
- Backup, restore rehearsal, observability and operational runbooks.

The optional [operations assistant](docs/operations/APPOPS_ASSISTANT.md) serves real local text
advice through `assistant.ops@1`, with a verified dedicated runtime and exact qualification gates.

ModelForge is designed for a small self-hosted fleet. It uses Docker Compose rather than Kubernetes,
and a GPU is needed only on nodes that serve GPU-backed capabilities.

## Project status

The current source is release candidate **1.3.0-rc.1**; the latest stable line is 1.2.x. ModelForge
runs in production on a single-node reference installation (one GPU host with Docker Compose).
Expect the 1.3 candidate to change before 1.3.0 is final, and read the
[upgrade guide](docs/UPGRADE.md) before moving an existing installation.

## Quick start

Requirements: Docker Engine 24+, Docker Compose 2+, Python 3.12 for the host-side tools, and at least
50 GiB free plus room for model weights.

```bash
python scripts/preflight.py
cp .env.example .env
# Generate and enter the distinct secrets described in docs/INSTALLATION.md.
docker compose -f docker-compose.yml -f docker-compose.production.yml up -d --build
```

Then verify the control plane and open the console:

```bash
curl http://127.0.0.1:8000/api/v1/health/live
curl http://127.0.0.1:8000/api/v1/health/ready
```

- Console: `http://127.0.0.1:3000`
- API documentation: `http://127.0.0.1:8000/docs`

`docker-compose.yml` by itself is for development. The production overlay requires separate
bootstrap, migration-owner and runtime database credentials and applies the production startup
guards. Follow the complete [installation guide](docs/INSTALLATION.md) before exposing an instance.

## First useful workflow

1. Enrol a compute node with a short-lived, single-use token.
2. Discover a model and resolve it to an immutable upstream commit.
3. Approve a download plan; the node agent quarantines, verifies and atomically promotes the files.
4. Register a versioned capability contract and promote an evidence-backed deployment.
5. Give an application a credential scoped only to the capability it needs.

The application calls a stable endpoint such as:

```bash
curl -X POST \
  -H "Authorization: Bearer $MODELFORGE_CLIENT_CREDENTIAL" \
  -H "Content-Type: application/json" \
  -d '{"input":["text to embed"]}' \
  http://127.0.0.1:8000/api/v1/capabilities/rag.embedding@1/invoke
```

The caller does not need to know the model name, artifact path, runtime or GPU node. See
[First run](docs/FIRST_RUN.md) and [Project integration](docs/PROJECT_INTEGRATION.md).

## Architecture

```mermaid
flowchart LR
    Apps[Applications] --> Gateway[Capability gateway]
    Gateway --> Scheduler[Placement scheduler]
    Scheduler --> Workers[Typed runtime workers]
    Agents[Outbound node agents] --> Control[Control plane]
    Control --> Scheduler
    Control --> DB[(PostgreSQL and Redis)]
    Control --> Artifacts[Verified model artifacts]
```

Important boundaries:

- exact model commits and container digests replace mutable names;
- `trust_remote_code` remains disabled;
- production changes require evidence and explicit approval;
- compute agents publish observations but cannot act as operators;
- runtime workers have no external network access by default;
- destructive and recovery actions are planned, bounded and audited.

The [system architecture](docs/architecture/SYSTEM_ARCHITECTURE.md),
[threat model](docs/security/THREAT_MODEL.md) and
[model supply-chain policy](docs/security/MODEL_SUPPLY_CHAIN_POLICY.md) describe these guarantees in
detail.

## Documentation

| Goal | Guide |
| --- | --- |
| Install or upgrade | [Installation](docs/INSTALLATION.md) · [Upgrade](docs/UPGRADE.md) |
| Enrol a compute node | [Node Agent](docs/NODE_AGENT.md) |
| Configure the platform | [Configuration](docs/CONFIGURATION.md) |
| Integrate an application | [Project integration](docs/PROJECT_INTEGRATION.md) |
| Operate and recover it | [Operations](docs/OPERATIONS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) |
| Review security | [Security](docs/SECURITY.md) · [Threat model](docs/security/THREAT_MODEL.md) |
| Understand compatibility | [Compatibility](docs/COMPATIBILITY.md) |
| See release changes | [Changelog](CHANGELOG.md) · [1.3.0-rc.1 release notes](docs/RELEASE_NOTES_v1.3.0-rc.1.md) |
| Browse everything | [Documentation index](docs/README.md) |

## Repository layout

```text
backend/          FastAPI control plane, persistence and migrations
frontend/         React operator console
node-agent/       Outbound compute-node observer and artifact acquirer
runtime-worker/   Isolated typed model runtime
config/           Example capability, policy and model manifests
docs/             User, architecture, operations and security documentation
scripts/          Preflight, bootstrap, release and recovery tools
```

## Diagnose readiness before invoking a model

| Symptom | Check first |
| --- | --- |
| Console opens but a capability is unavailable | Approved artifact revision, capability binding and runtime readiness. |
| A node is visible but cannot host the model | Hardware inventory, placement requirements and available capacity. |
| Invocation is denied | Caller credentials and the granted capability scope. |
| A replacement model is not promoted | Required validation evidence and the promotion/canary decision. |

Keep a working revision available for rollback. A downloaded weight file, a registered node or an accessible console alone does not establish a qualified serving route. Check the model's own license and resource requirements before acquiring its artifacts.

## Development

Each component keeps its own pinned dependencies and tests. The protected-branch validation installs
all four components, runs linting, strict type checks, tests and the frontend build, verifies Compose
projections, scans for secrets, and audits Python and production npm dependencies.

```bash
python -m pytest backend/tests -q
python -m pytest node-agent/tests -q
python -m pytest runtime-worker/tests -q
cd frontend && npm ci && npm test -- --run && npm run build
```

See [CONTRIBUTING.md](CONTRIBUTING.md) before proposing a change and [SECURITY.md](SECURITY.md) for
private vulnerability reporting.

## License

ModelForge is licensed under **GNU AGPL-3.0-or-later**. If you run a modified version for users over
a network, the AGPL requires that those users can obtain the corresponding source. See
[LICENSE](LICENSE). Downloaded models, model weights and datasets retain their own upstream license
terms and are not relicensed by ModelForge.
