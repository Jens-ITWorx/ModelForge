from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import (
    Base,
    ExternalCreativeCpuAllocation,
    ExternalCreativeCpuCompletion,
    ExternalCreativeCpuPool,
    ExternalCreativeCpuResource,
)
from modelforge_api.services import recovery_fingerprint as fingerprint_module
from modelforge_api.services.external_creative import resources as governance_resources
from modelforge_api.services.recovery import RecoveryService
from modelforge_api.services.recovery_fingerprint import (
    CREATIVE_CPU_ALLOCATION_TABLE,
    CREATIVE_CPU_RESTORE_ERROR,
    CREATIVE_CPU_TABLES,
    FingerprintCompatibility,
    audit_fingerprint_differences_are_compatible,
    fingerprint_compatibility,
    semantic_fingerprint,
)
from modelforge_api.services.recovery_postgres import PostgresTarget
from modelforge_api.settings import Settings

TARGET = PostgresTarget("localhost", 5432, "fixture", "fixture", None)
SCHEMA = "20260909_0032a"


def _fingerprint(engine: Engine) -> dict[str, Any]:
    # Production fingerprints a restored target through its own engine, not an ORM session
    # (whose raw-audit guard rejects reflection of tables outside the declarative metadata).
    with engine.connect() as connection:
        return semantic_fingerprint(connection)


class SQLiteRecoveryTarget:
    """Execute the actual bounded reconciliation SQL; emulate only PostgreSQL table discovery."""

    def __init__(self, session: Session):
        self.session = session

    def scalar(self, _target: PostgresTarget, sql: str) -> str:
        if "information_schema.tables" in sql:
            return "1"
        result = self.session.execute(text(sql))
        return str(result.scalar() or 0) if result.returns_rows else ""


def test_cpu_tables_are_a_complete_independent_fingerprint_group() -> None:
    assert {
        "external_creative_cpu_pools",
        "external_creative_cpu_resources",
        "external_creative_cpu_allocations",
        "external_creative_cpu_completions",
    } == CREATIVE_CPU_TABLES
    assert CREATIVE_CPU_ALLOCATION_TABLE == "external_creative_cpu_allocations"


@pytest.mark.parametrize("tool", ["ffmpeg", "deepfilternet"])
def test_restore_marks_active_cpu_reservation_uncertain_and_preserves_evidence(
    tool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    # On the live baseline the 0031 governance tables live outside the declarative metadata.
    assert governance_resources.metadata is not None
    governance_resources.metadata.create_all(engine)
    now = datetime.now(UTC)
    allocation_id = uuid4()
    with Session(engine) as session:
        session.execute(text("CREATE TABLE alembic_version(version_num VARCHAR(32))"))
        session.execute(text("INSERT INTO alembic_version VALUES ('20260909_0032a')"))
        pool = ExternalCreativeCpuPool(
            id=uuid4(),
            compute_node_id=uuid4(),
            environment="lab",
            approved=True,
            allocatable_cpu_millicores=4_000,
            allocatable_ram_bytes=2 * 1024**3,
            max_ttl_seconds=600,
            updated_at=now,
        )
        resource = ExternalCreativeCpuResource(
            id=uuid4(),
            project_id=uuid4(),
            pool_id=pool.id,
            resource_ref="privatemuse.audio-enhancement@1",
            workload="audio_enhancement",
            provider_resource_id="deepfilternet3" if tool == "deepfilternet" else "ffmpeg-soxr",
            approved=True,
            updated_at=now,
        )
        allocation = ExternalCreativeCpuAllocation(
            id=allocation_id,
            service_client_id=uuid4(),
            project_id=resource.project_id,
            pool_id=pool.id,
            resource_id=resource.id,
            compute_node_id=pool.compute_node_id,
            request_id="restore-fixture",
            idempotency_key="restore-fixture",
            request_sha256="1" * 64,
            installation_id="privatemuse-lab",
            provider_execution_id="process-restore",
            workload="audio_enhancement",
            resource_ref=resource.resource_ref,
            provider_resource_id=resource.provider_resource_id,
            requested_cpu_millicores=2_000,
            requested_ram_bytes=512 * 1024**2,
            priority="interactive",
            ttl_seconds=300,
            state="granted",
            decision_code="CPU_CAPACITY_GRANTED",
            decision_evidence={"preserve": "exact"},
            acquired_at=now,
            heartbeat_at=now,
            expires_at=now,
        )
        completion = ExternalCreativeCpuCompletion(
            id=uuid4(),
            allocation_id=allocation_id,
            request_id="complete-restore",
            provider_execution_id="process-restore",
            tool=tool,
            tool_version="8.0.1",
            runtime="python-pytorch" if tool == "deepfilternet" else "native",
            python_version="3.12.7" if tool == "deepfilternet" else None,
            pytorch_version="2.5.1+cpu" if tool == "deepfilternet" else None,
            execution_device="cpu" if tool == "deepfilternet" else None,
            model_id="deepfilternet3" if tool == "deepfilternet" else None,
            model_revision="a" * 40 if tool == "deepfilternet" else None,
            model_artifact_sha256="6" * 64 if tool == "deepfilternet" else None,
            command_sha256="2" * 64,
            started_at=now,
            completed_at=now,
            outcome="succeeded",
            exit_code=0,
            input_sha256="3" * 64,
            output_sha256="4" * 64,
            observed_peak_ram_bytes=128 * 1024**2,
            evidence_sha256="5" * 64,
        )
        session.add_all([pool, resource, allocation, completion])
        session.commit()
        source = _fingerprint(engine)
        assert source["tables"][CREATIVE_CPU_ALLOCATION_TABLE]["restore_projection"] != {
            key: value
            for key, value in source["tables"][CREATIVE_CPU_ALLOCATION_TABLE].items()
            if key != "restore_projection"
        }, "a granted row must project to a different (uncertain) digest"
        # Without reconciliation the restored allocations still claim a live grant.
        assert not fingerprint_module._creative_cpu_recovery_matches(source, source)

        service = RecoveryService(session, Settings(_env_file=None))
        service.engine = SQLiteRecoveryTarget(session)  # type: ignore[assignment]
        assert service._creative_cpu_allocation_residuals(TARGET) == 1
        assert service._reconcile_creative_cpu_allocations(TARGET) == 1
        session.expire_all()
        restored_row = session.get(ExternalCreativeCpuAllocation, allocation_id)
        assert restored_row.state == "uncertain"
        assert restored_row.decision_code == CREATIVE_CPU_RESTORE_ERROR
        assert restored_row.uncertain_at is not None
        assert restored_row.expires_at is None
        assert restored_row.decision_evidence == {"preserve": "exact"}
        assert session.get(ExternalCreativeCpuCompletion, completion.id).evidence_sha256 == "5" * 64
        assert service._creative_cpu_allocation_residuals(TARGET) == 0
        assert service._reconcile_creative_cpu_allocations(TARGET) == 0

        restored = _fingerprint(engine)
        for name in CREATIVE_CPU_TABLES - {CREATIVE_CPU_ALLOCATION_TABLE}:
            assert source["tables"][name] == restored["tables"][name]
        assert fingerprint_module._creative_cpu_recovery_matches(source, restored)

        # The CPU layer is transparent: it strips its four tables and defers to the live
        # (pre-0032a) layers, whose verdict it neither weakens nor strengthens.
        inner = fingerprint_module._pre_creative_cpu_compatibility(
            fingerprint_module._without_creative_cpu(source),
            fingerprint_module._without_creative_cpu(restored),
            source_schema_revision="20260909_0032",
        )
        contract = fingerprint_compatibility(source, restored, source_schema_revision=SCHEMA)
        assert contract.compatible is inner.compatible
        assert contract.mode == (
            f"CREATIVE_CPU_STRICT|{inner.mode}" if inner.compatible else "INCOMPATIBLE"
        )

        # With the live layers accepting, only the CPU evidence decides the READY gates.
        accepted = FingerprintCompatibility(True, "LIVE_BASE", False, "fixture")
        monkeypatch.setattr(
            fingerprint_module, "_pre_creative_cpu_compatibility",
            lambda *_args, **_kwargs: accepted,
        )
        monkeypatch.setattr(fingerprint_module, "_pre_creative_cpu_audit", lambda *_args: True)
        contract = fingerprint_compatibility(source, restored, source_schema_revision=SCHEMA)
        assert contract == FingerprintCompatibility(
            True, "CREATIVE_CPU_STRICT|LIVE_BASE", False, "fixture"
        )
        assert audit_fingerprint_differences_are_compatible(source, restored, contract)
        # A restore whose reconciliation did not run is not READY.
        assert not audit_fingerprint_differences_are_compatible(source, source, contract)
        if tool == "deepfilternet":
            completion.model_artifact_sha256 = "7" * 64
            session.commit()
            tampered = _fingerprint(engine)
            assert not audit_fingerprint_differences_are_compatible(source, tampered, contract)
        else:
            completion.observed_peak_ram_bytes += 1
            session.commit()
            tampered = _fingerprint(engine)
            assert not audit_fingerprint_differences_are_compatible(source, tampered, contract)
    engine.dispose()


def _empty_cpu_fingerprint_pair(engine: Engine) -> tuple[dict[str, Any], dict[str, Any]]:
    restored = _fingerprint(engine)
    source = fingerprint_module._without_creative_cpu(restored)
    return source, restored


def test_pre_cpu_backup_restores_only_into_empty_cpu_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    governance_resources.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version(version_num VARCHAR(32))"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('20260909_0032a')"))
    source, restored = _empty_cpu_fingerprint_pair(engine)
    assert not CREATIVE_CPU_TABLES & set(source["tables"])
    accepted = FingerprintCompatibility(True, "LIVE_BASE", False, "fixture")
    monkeypatch.setattr(
        fingerprint_module, "_pre_creative_cpu_compatibility",
        lambda *_args, **_kwargs: accepted,
    )
    monkeypatch.setattr(fingerprint_module, "_pre_creative_cpu_audit", lambda *_args: True)
    contract = fingerprint_compatibility(
        source, restored, source_schema_revision="20260909_0032"
    )
    assert contract.mode == "CREATIVE_CPU_UPGRADE|LIVE_BASE"
    assert audit_fingerprint_differences_are_compatible(source, restored, contract)

    with Session(engine) as session:
        session.add(ExternalCreativeCpuPool(
            id=uuid4(), compute_node_id=uuid4(), environment="lab", approved=True,
            allocatable_cpu_millicores=1_000, allocatable_ram_bytes=1024, max_ttl_seconds=60,
        ))
        session.commit()
    populated = _fingerprint(engine)
    rejected = fingerprint_compatibility(
        source, populated, source_schema_revision="20260909_0032"
    )
    assert not rejected.compatible
    assert not audit_fingerprint_differences_are_compatible(source, populated, contract)
    engine.dispose()


def test_backup_at_the_merge_head_restores_exactly_with_cpu_state() -> None:
    """A backup taken at 20261118_0040 carries CPU state and is judged by the RC head's layers."""

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version(version_num VARCHAR(32))"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('20261118_0040')"))
    with Session(engine) as session:
        session.add(ExternalCreativeCpuPool(
            id=uuid4(), compute_node_id=uuid4(), environment="lab", approved=True,
            allocatable_cpu_millicores=1_000, allocatable_ram_bytes=1024, max_ttl_seconds=60,
        ))
        session.commit()
    source = _fingerprint(engine)
    restored = _fingerprint(engine)
    assert set(source["tables"]) >= CREATIVE_CPU_TABLES
    contract = fingerprint_compatibility(source, restored, source_schema_revision="20261118_0040")
    assert contract.compatible and contract.mode.startswith("CREATIVE_CPU_STRICT|")
    assert audit_fingerprint_differences_are_compatible(source, restored, contract)
    engine.dispose()
