# ModelForge documentation

Start with the [project README](../README.md) for what ModelForge is and a quick start. This page
maps the rest of the documentation by what you want to do.

## Install and run

| Guide | Use it to |
| --- | --- |
| [Installation](INSTALLATION.md) | Install a production-shaped control plane with separated database roles. |
| [First run](FIRST_RUN.md) | Enrol a node, acquire a model and serve a first capability. |
| [Configuration](CONFIGURATION.md) | Look up every environment variable and its default. |
| [Node agent](NODE_AGENT.md) | Enrol and run an outbound-only compute node. |
| [Unraid deployment](UNRAID_DEPLOYMENT.md) | Place state and artifacts on an Unraid host. |
| [Upgrade](UPGRADE.md) | Move between releases and schema revisions safely. |
| [Compatibility](COMPATIBILITY.md) | Check supported versions, protocols and runtimes. |

## Integrate an application

- [Project integration](PROJECT_INTEGRATION.md): credentials, capability calls and error handling.
- [Capabilities](CAPABILITIES.md): the catalogue of stable capability contracts.
- [Client libraries](../clients/README.md): Python and TypeScript clients.

## Operate

- [Operations](OPERATIONS.md) and [Troubleshooting](TROUBLESHOOTING.md) are the entry points.
- [operations/](operations/) holds the runbooks (`RUNBOOK_*.md`) for node loss, GPU pressure,
  database restore, full disaster recovery and more, plus guides for the GPU scheduler, model
  updates, scheduled backups, operator access and the optional
  [operations assistant](operations/APPOPS_ASSISTANT.md).

## Security

- [Security overview](SECURITY.md) and the [vulnerability policy](../SECURITY.md).
- [security/](security/): threat model, model supply-chain policy, quarantine and verification,
  service authentication, execution approvals and the release gate. `security/sbom/` holds the
  generated SBOM and image provenance.

## Architecture

- [System architecture](architecture/SYSTEM_ARCHITECTURE.md) and
  [domain model](architecture/DOMAIN_MODEL.md) explain the core boundaries.
- [architecture/](architecture/) has one document per subsystem (registry, scheduler, gateway,
  lifecycle, migrations, recovery, observability, …).
- [architecture/adr/](architecture/adr/) records the architecture decisions in order.

## Product

- [Product charter](product/PRODUCT_CHARTER.md), [roadmap](product/ROADMAP.md),
  [model lifecycle](product/MODEL_LIFECYCLE.md) and [UX blueprint](product/UX_BLUEPRINT.md).

## Releases and evidence

- [Changelog](../CHANGELOG.md) and the `RELEASE_NOTES_v*.md` files in this directory; the current
  candidate is [1.3.0-rc.1](RELEASE_NOTES_v1.3.0-rc.1.md).
- [quality/](quality/) keeps dated milestone verification, release qualification and the RC gap
  matrix of the reference installation. It is engineering history, not configuration: names such
  as `gpu_node.lan` refer to that installation.
- [Publication and source hygiene](PUBLICATION.md) and [licensing](LICENSING.md).
