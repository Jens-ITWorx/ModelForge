from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from http_contract_fakes import isolated_http_contract  # noqa: F401 - opt-in pytest fixture
from pydantic import SecretStr
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from modelforge_api.api.routes.registry import get_registry_service
from modelforge_api.domain.enums import ArtifactStatus, StorageRootStatus
from modelforge_api.domain.registry import (
    ArtifactCreate,
    ArtifactLocationCreate,
    DerivedArtifactCreate,
    ModelCreate,
    ModelUpdate,
    RevisionCreate,
    StorageRootCreate,
    StorageRootObservation,
)
from modelforge_api.main import app
from modelforge_api.persistence.models import (
    AuditEvent,
    Base,
    ComputeNode,
    DerivedArtifact,
    DerivedArtifactSource,
    Model,
    ModelArtifact,
    ModelRevision,
)
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.registry import (
    RegistryConflict,
    RegistryService,
    seed_candidate_registry,
)
from modelforge_api.settings import Settings, get_settings

pytestmark = pytest.mark.usefixtures("isolated_http_contract")


def _test_operator_credential() -> str:
    return "registry-test-operator"


def _operator_headers() -> dict[str, str]:
    return {"X-ModelForge-Admin-Token": _test_operator_credential()}


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as value:
        yield value


def create_model(service: RegistryService, key: str = "registry-test"):
    return service.create_model(
        ModelCreate(
            key=key,
            display_name="Registry Test",
            description="locally governed metadata",
            upstream_provider="example",
            upstream_source=f"example/{key}",
            upstream_metadata={"repository_id": f"example/{key}"},
            local_metadata={"owner": "modelops"},
            interpretation_metadata={"intended_capabilities": ["assistant.general"]},
            license_metadata={"status": "unknown", "spdx_id": None},
        )
    )


def create_revision(service: RegistryService, model_id: uuid.UUID, suffix: str = "a"):
    return service.create_revision(
        model_id,
        RevisionCreate(
            upstream_revision="main",
            resolved_commit_sha=suffix * 40,
            metadata_snapshot={"source": "operator"},
        ),
    )


def create_node_and_root(service: RegistryService, session: Session, path: Path):
    node = ComputeNode(key=f"node-{uuid.uuid4()}", hostname="test-node")
    session.add(node)
    session.commit()
    return service.create_storage_root(
        StorageRootCreate(
            compute_node_id=node.id,
            name="model-cache",
            path=str(path),
            reserve_bytes=10,
            reserve_percent=10,
        )
    )


def test_seed_is_idempotent_and_preserves_local_admin_metadata(session: Session) -> None:
    manifests = ManifestRegistry()
    assert seed_candidate_registry(session, manifests) == 15
    model = session.scalar(select(Model).where(Model.key == "qwen-general"))
    assert model is not None
    model.local_metadata = {"owner": "Jens", "review_status": "reviewed"}
    session.commit()
    assert seed_candidate_registry(session, manifests) == 0
    session.refresh(model)
    assert model.local_metadata == {"owner": "Jens", "review_status": "reviewed"}
    assert session.query(Model).count() == 15
    assert model.license_metadata == {"status": "unknown", "spdx_id": None, "source": None}


def test_model_crud_deprecation_and_audit(session: Session) -> None:
    service = RegistryService(session)
    model = create_model(service)
    updated = service.update_model(
        model.id,
        ModelUpdate(display_name="Renamed", local_metadata={"owner": "platform"}),
    )
    assert updated.display_name == "Renamed"
    assert updated.local_metadata == {"owner": "platform"}
    deprecated = service.deprecate_model(model.id)
    assert deprecated.lifecycle == "deprecated" and deprecated.deprecated_at is not None
    archived = service.archive_model(model.id)
    assert archived.lifecycle == "archived"
    service.delete("model", model.id)
    assert session.get(Model, model.id) is None
    actions = set(session.scalars(select(AuditEvent.action)))
    assert {
        "MODEL_CREATED",
        "MODEL_UPDATED",
        "MODEL_DEPRECATED",
        "MODEL_ARCHIVED",
        "MODEL_DELETED",
    } <= actions


def test_exact_revision_is_immutable_and_duplicate_is_rejected(session: Session) -> None:
    service = RegistryService(session)
    model = create_model(service)
    revision = create_revision(service, model.id)
    assert revision.immutable_at is not None
    with pytest.raises(RegistryConflict, match="already registered"):
        create_revision(service, model.id)
    entity = session.get(ModelRevision, revision.id)
    assert entity is not None
    entity.resolved_commit_sha = "b" * 40
    with pytest.raises(ValueError, match="immutable approved fields"):
        session.commit()
    session.rollback()


def test_streaming_hash_verification_good_corrupt_and_missing(
    session: Session, tmp_path: Path
) -> None:
    service = RegistryService(session)
    model = create_model(service)
    revision = create_revision(service, model.id)
    root = create_node_and_root(service, session, tmp_path)
    payload = b"safe static artifact bytes"
    target = tmp_path / "weights.bin"
    target.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    artifact = service.create_artifact(
        revision.id,
        ArtifactCreate(
            filename="weights.bin",
            artifact_type="weights",
            serialization_format="safetensors",
            sha256=digest,
            size_bytes=len(payload),
            status=ArtifactStatus.LOCAL,
            locations=[
                ArtifactLocationCreate(
                    storage_root_id=root.id,
                    relative_path="weights.bin",
                    status=ArtifactStatus.LOCAL,
                )
            ],
        ),
    )
    location_id = artifact.locations[0].id
    verified = service.verify_artifact(artifact.id, location_id)
    assert verified.status is ArtifactStatus.VERIFIED
    assert (
        service.repo.artifact(artifact.id).verification_details["inspection"]
        == "streaming_sha256_only"
    )  # type: ignore[union-attr]
    target.write_bytes(b"tampered")
    assert service.verify_artifact(artifact.id, location_id).status is ArtifactStatus.CORRUPT
    target.unlink()
    assert service.verify_artifact(artifact.id, location_id).status is ArtifactStatus.MISSING


def test_multiple_locations_are_not_artifact_identity(session: Session, tmp_path: Path) -> None:
    service = RegistryService(session)
    model = create_model(service)
    revision = create_revision(service, model.id)
    first_root = create_node_and_root(service, session, tmp_path / "one")
    second_root = create_node_and_root(service, session, tmp_path / "two")
    artifact = service.create_artifact(
        revision.id,
        ArtifactCreate(
            filename="model.safetensors",
            artifact_type="weights",
            serialization_format="safetensors",
            sha256="c" * 64,
            size_bytes=42,
            locations=[
                ArtifactLocationCreate(storage_root_id=first_root.id, relative_path="a/model.bin"),
                ArtifactLocationCreate(storage_root_id=second_root.id, relative_path="b/model.bin"),
            ],
        ),
    )
    assert len(artifact.locations) == 2
    assert {item.artifact_id for item in artifact.locations} == {artifact.id}


def test_multi_source_derived_lineage_and_dependency_safe_delete(
    session: Session,
) -> None:
    service = RegistryService(session)
    model = create_model(service)
    revision = create_revision(service, model.id)
    sources = []
    for digest, name in (("d" * 64, "weights.bin"), ("e" * 64, "tokenizer.json")):
        sources.append(
            service.create_artifact(
                revision.id,
                ArtifactCreate(
                    filename=name,
                    artifact_type="source",
                    serialization_format="raw",
                    sha256=digest,
                    size_bytes=10,
                ),
            )
        )
    derived = service.create_derived(
        DerivedArtifactCreate(
            revision_id=revision.id,
            source_artifact_ids=[item.id for item in sources],
            filename="bundle.gguf",
            artifact_type="weights",
            sha256="f" * 64,
            size_bytes=20,
            transformation_type="format_conversion",
            tool="converter",
            tool_version="1.2.3",
            configuration={"precision": "fp16"},
            environment_snapshot={"container_digest": "sha256:" + "1" * 64},
        )
    )
    assert [item.sha256 for item in derived.sources] == ["d" * 64, "e" * 64]
    with pytest.raises(RegistryConflict) as blocked:
        service.delete("model_artifact", sources[0].id)
    assert blocked.value.details["dependencies"][0]["resource_type"] == "derived_artifact"
    with pytest.raises(RegistryConflict):
        service.delete("model_revision", revision.id)
    actions = list(session.scalars(select(AuditEvent.action)))
    assert "DERIVED_ARTIFACT_REGISTERED" in actions
    assert "REGISTRY_DELETE_BLOCKED" in actions


def test_storage_capacity_guards_unknown_read_only_and_reserve(
    session: Session, tmp_path: Path
) -> None:
    service = RegistryService(session)
    root = create_node_and_root(service, session, tmp_path)
    unknown = service.check_capacity(root.id, 1)
    assert not unknown.allowed and unknown.status is StorageRootStatus.UNKNOWN
    observed = service.observe_storage_root(
        root.id,
        StorageRootObservation(
            writable=False,
            capacity_bytes=1000,
            free_bytes=500,
            details={"probe": "remote-node-agent"},
        ),
    )
    assert observed.status is StorageRootStatus.READ_ONLY
    service.observe_storage_root(
        root.id,
        StorageRootObservation(writable=True, capacity_bytes=1000, free_bytes=500),
    )
    assert service.check_capacity(root.id, 400).allowed
    blocked = service.check_capacity(root.id, 401)
    assert not blocked.allowed and blocked.usable_bytes == 400


def test_typed_paginated_api_and_structured_delete_conflict() -> None:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        service = RegistryService(session)
        settings = Settings(
            _env_file=None,
            operator_api_key=SecretStr(_test_operator_credential()),
        )
        app.dependency_overrides[get_registry_service] = lambda: service
        app.dependency_overrides[get_settings] = lambda: settings
        try:
            with TestClient(app) as client:
                created = client.post(
                    "/api/v1/models",
                    headers=_operator_headers(),
                    json={
                        "key": "api-model",
                        "display_name": "API Model",
                        "source_type": "custom",
                        "upstream_provider": "internal",
                        "upstream_source": "internal/api-model",
                        "upstream_metadata": {"verification": "unverified"},
                        "local_metadata": {"owner": "test"},
                        "interpretation_metadata": {},
                        "modalities": [],
                        "parameter_metadata": {},
                        "license_metadata": {"status": "unknown"},
                        "lifecycle": "candidate",
                    },
                )
                assert created.status_code == 201
                model_id = created.json()["id"]
                page = client.get(
                    "/api/v1/models?page=1&page_size=1&search=API",
                    headers=_operator_headers(),
                ).json()
                assert page["total"] == 1 and page["items"][0]["id"] == model_id
                revision = client.post(
                    f"/api/v1/models/{model_id}/revisions",
                    headers=_operator_headers(),
                    json={
                        "upstream_revision": "release",
                        "resolved_commit_sha": "a" * 40,
                        "metadata_snapshot": {},
                    },
                )
                assert revision.status_code == 201
                conflict = client.delete(f"/api/v1/models/{model_id}", headers=_operator_headers())
                assert conflict.status_code == 409
                details = conflict.json()["error"]["details"]["dependencies"]
                assert details[0]["resource_type"] == "model_revision"
                assert details[0]["relation"] == "revision"
        finally:
            app.dependency_overrides.clear()


def test_child_registry_lists_page_in_sql_with_total_and_stable_order() -> None:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        service = RegistryService(session)
        model = create_model(service, key="paged-registry-test")
        timestamp = datetime(2026, 1, 1, tzinfo=UTC)
        revisions = [
            ModelRevision(
                id=uuid.UUID(int=index + 1),
                model_id=model.id,
                upstream_revision=f"release-{index:03d}",
                resolved_commit_sha=f"{index + 1:040x}",
                metadata_snapshot={},
                discovered_at=timestamp,
                immutable_at=timestamp,
            )
            for index in range(101)
        ]
        artifacts = [
            ModelArtifact(
                id=uuid.UUID(int=1000 + index),
                revision_id=revisions[0].id,
                filename=f"artifact-{index // 10:02d}.bin",
                artifact_type="weights",
                serialization_format="raw",
                storage_uri=None,
                sha256=f"{index + 1:064x}",
                size_bytes=index,
                security_status="unverified",
                license_status="unknown",
                status="remote",
                verification_details={},
                quarantined=True,
                immutable_at=timestamp,
            )
            for index in range(101)
        ]
        derived_artifacts = [
            DerivedArtifact(
                id=uuid.UUID(int=2000 + index),
                source_artifact_id=artifacts[0].id,
                revision_id=revisions[0].id,
                filename=f"derived-{index // 7:02d}.bin",
                artifact_type="weights",
                transformation_type="format_conversion",
                storage_uri=None,
                sha256=f"{index + 1001:064x}",
                size_bytes=index,
                derivation_tool="converter",
                derivation_tool_version="1.0",
                derivation_arguments={},
                environment_snapshot={},
                status="remote",
                verification_details={},
                immutable_at=timestamp,
            )
            for index in range(101)
        ]
        session.add_all([*revisions, *artifacts, *derived_artifacts])
        session.add_all(
            DerivedArtifactSource(
                derived_artifact_id=item.id,
                source_artifact_id=artifacts[0].id,
                ordinal=0,
                source_sha256=artifacts[0].sha256,
            )
            for item in derived_artifacts
        )
        session.commit()
        revision_id = revisions[0].id
        revision_ids = [str(item.id) for item in sorted(revisions, key=lambda item: item.id.int)]
        artifact_ids = [
            str(item.id)
            for item in sorted(artifacts, key=lambda item: (item.filename, item.id.int))
        ]
        derived_ids = [
            str(item.id)
            for item in sorted(
                derived_artifacts, key=lambda item: (item.filename, item.id.int)
            )
        ]
        session.expunge_all()

        settings = Settings(
            _env_file=None,
            operator_api_key=SecretStr(_test_operator_credential()),
        )
        app.dependency_overrides[get_registry_service] = lambda: service
        app.dependency_overrides[get_settings] = lambda: settings
        statements: list[str] = []

        def capture_sql(
            _connection: Any,
            _cursor: Any,
            statement: str,
            _parameters: Any,
            _context: Any,
            _executemany: bool,
        ) -> None:
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)

        event.listen(engine, "before_cursor_execute", capture_sql)
        try:
            with TestClient(app) as client:
                cases = [
                    (
                        f"/api/v1/models/{model.id}/revisions",
                        "MODEL_REVISIONS",
                        revision_ids,
                    ),
                    (
                        f"/api/v1/revisions/{revision_id}/artifacts",
                        "MODEL_ARTIFACTS",
                        artifact_ids,
                    ),
                    (
                        f"/api/v1/revisions/{revision_id}/derived-artifacts",
                        "DERIVED_ARTIFACTS",
                        derived_ids,
                    ),
                ]
                for path, table, expected_ids in cases:
                    statements.clear()
                    response = client.get(
                        f"{path}?page=2&page_size=20",
                        headers=_operator_headers(),
                    )
                    assert response.status_code == 200
                    payload = response.json()
                    assert payload["page"] == 2
                    assert payload["page_size"] == 20
                    assert payload["total"] == 101
                    assert payload["pages"] == 6
                    assert [item["id"] for item in payload["items"]] == expected_ids[20:40]

                    table_selects = [
                        statement
                        for statement in statements
                        if f"FROM {table}" in statement.upper()
                        and (
                            "COUNT(" in statement.upper()
                            or ("LIMIT" in statement.upper() and "OFFSET" in statement.upper())
                        )
                    ]
                    row_selects = [
                        statement for statement in table_selects if "COUNT(" not in statement.upper()
                    ]
                    count_selects = [
                        statement for statement in table_selects if "COUNT(" in statement.upper()
                    ]
                    assert len(row_selects) == 1
                    assert "LIMIT" in row_selects[0].upper()
                    assert "OFFSET" in row_selects[0].upper()
                    assert len(count_selects) == 1

                missing_model = client.get(
                    f"/api/v1/models/{uuid.uuid4()}/revisions",
                    headers=_operator_headers(),
                )
                missing_revision = uuid.uuid4()
                missing_artifacts = client.get(
                    f"/api/v1/revisions/{missing_revision}/artifacts",
                    headers=_operator_headers(),
                )
                missing_derived = client.get(
                    f"/api/v1/revisions/{missing_revision}/derived-artifacts",
                    headers=_operator_headers(),
                )
                assert missing_model.status_code == 404
                assert missing_artifacts.status_code == 404
                assert missing_derived.status_code == 404
        finally:
            event.remove(engine, "before_cursor_execute", capture_sql)
            app.dependency_overrides.clear()
    engine.dispose()
