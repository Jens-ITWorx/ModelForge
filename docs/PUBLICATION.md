# Publication and source hygiene

## Publication model

This repository is the public source of ModelForge. Its history starts from a reviewed root
commit; the earlier private engineering history, which contained private network addresses,
deployment paths and production evidence, is not part of it and is retained privately by the
owner.

The previous separate public mirror (`ModelForge-Public`, fed by an export workflow) is retired.
The export tooling remains because the clean-candidate acceptance workflow uses it to prove that
a release renders, builds and installs from exactly the reviewed file set.

## What stays out of the source tree

- secrets, `.env` files, private keys, certificates and credential material;
- private IP addresses, internal hostnames, SSH commands and personal paths;
- local AI-assistant and agent state (`.claude/`, `.codex/`, `.agents/`, `AGENTS.md`,
  `CLAUDE.md`), which `.gitignore` excludes;
- model weights, datasets, caches, generated backups and release archives.

Examples and tests use documentation-only identities: `example.com` and `*.example.test` hosts,
the `192.0.2.0/24` documentation range, and `*.lan` placeholders for a reference installation.
`docs/quality/` keeps dated engineering and release evidence of the reference installation; it is
history, not configuration.

## Checks before every merge

1. `gitleaks git` over the branch (the managed validation runs it with the repository
   configuration).
2. `node scripts/export-public-source.mjs --output <new-directory> --report <file>` must report
   no findings: it rejects private IPv4 addresses, the private Git host, personal Windows paths,
   root SSH commands and private integration names in the reviewed file set.
3. The component test suites, as described in [CONTRIBUTING.md](../CONTRIBUTING.md).

Pull requests from forks must not receive internal secrets or run automatically on the
self-hosted runners: those share a private network. The managed validation therefore runs on
owner dispatch and trusted branches only until a runner with enforced private-network egress
denial exists.

## License decision

The owner selected **AGPL-3.0-or-later** on 2026-09-01. ModelForge is a network-accessible,
self-hosted application; the AGPL keeps modifications made available over a network available to
those users and protects the platform from closed hosted forks.

The license covers ModelForge source and distributions. Downloaded model repositories, weights,
datasets and other third-party artifacts retain their own upstream terms. The exporter verifies the
approved canonical license digest before creating a public candidate.
