"""Closed, typed boundary for project-owned stateful migrations.

The control plane stores intent and evidence. Concrete adapters implement these
operations in their project data plane; neither plans nor API clients can
submit code, SQL, shell commands, paths, or arbitrary operation names.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Protocol

from modelforge_api.domain.migration_contracts import (
    AdapterContract,
    BatchReport,
    CutoverReport,
    PreflightReport,
    RollbackReport,
    ShadowReport,
    ValidationReport,
)


@dataclass(frozen=True, slots=True)
class SourceItemIdentity:
    item_id: str
    content_hash: str
    source_revision: str


@dataclass(frozen=True, slots=True)
class ExternalMigrationTruth:
    active_target: str
    source_exists: bool
    target_exists: bool
    target_healthy: bool
    fingerprint: str


class MigrationAdapter(Protocol):
    """Adapter contract; implementations are packaged code, never user payloads."""

    contract: AdapterContract

    async def preflight(self) -> PreflightReport: ...

    async def create_shadow_target(self) -> ExternalMigrationTruth: ...

    def enumerate_source_items(self) -> AsyncIterator[SourceItemIdentity]: ...

    async def transform_batch(self, items: Sequence[SourceItemIdentity]) -> BatchReport: ...

    async def validate_target(self) -> ValidationReport: ...

    async def shadow_compare(self) -> ShadowReport: ...

    async def cutover(self) -> CutoverReport: ...

    async def rollback(self) -> RollbackReport: ...

    async def inspect_external_state(self) -> ExternalMigrationTruth: ...


REQUIRED_REINDEX_OPERATIONS = frozenset(
    {
        "preflight",
        "create_shadow_target",
        "enumerate_source_items",
        "transform_batch",
        "write_batch",
        "validate_batch",
        "finalize_backfill",
        "validate_target",
        "shadow_compare",
        "cutover",
        "rollback",
        "inspect_external_state",
    }
)


def assert_reindex_adapter(contract: AdapterContract) -> None:
    missing = REQUIRED_REINDEX_OPERATIONS - contract.operations
    if missing:
        raise ValueError(f"migration adapter lacks required typed operations: {sorted(missing)}")
