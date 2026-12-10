from __future__ import annotations

import uuid
from typing import Any, TypeVar

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from modelforge_api.persistence.models import (
    ArtifactLocation,
    DerivedArtifact,
    DerivedArtifactSource,
    Model,
    ModelArtifact,
    ModelRevision,
    ModelUpdateNotice,
    ModelUpdateWatch,
    RuntimeProfile,
    StorageRoot,
)

T = TypeVar("T")


class RegistryRepository:
    """Persistence-only operations for the M2 registry aggregate."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def page_models(
        self,
        *,
        page: int,
        page_size: int,
        search: str | None = None,
        lifecycle: str | None = None,
        source_type: str | None = None,
    ) -> tuple[list[Model], int]:
        query = select(Model)
        count_query = select(func.count()).select_from(Model)
        filters: list[Any] = []
        if search:
            pattern = f"%{search.lower()}%"
            filters.append(
                func.lower(Model.display_name).like(pattern)
                | func.lower(Model.key).like(pattern)
                | func.lower(Model.upstream_source).like(pattern)
            )
        if lifecycle:
            filters.append(Model.lifecycle == lifecycle)
        if source_type:
            filters.append(Model.source_type == source_type)
        if filters:
            query = query.where(*filters)
            count_query = count_query.where(*filters)
        total = int(self.session.scalar(count_query) or 0)
        items = list(
            self.session.scalars(
                query.options(selectinload(Model.revisions).selectinload(ModelRevision.artifacts))
                .order_by(Model.display_name, Model.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        return items, total

    def model(self, model_id: uuid.UUID) -> Model | None:
        return self.session.scalar(
            select(Model)
            .where(Model.id == model_id)
            .options(selectinload(Model.revisions).selectinload(ModelRevision.artifacts))
        )

    def model_exists(self, model_id: uuid.UUID) -> bool:
        return self.session.scalar(select(Model.id).where(Model.id == model_id)) is not None

    def model_by_key(self, key: str) -> Model | None:
        return self.session.scalar(select(Model).where(Model.key == key))

    def model_by_source(self, source: str) -> Model | None:
        return self.session.scalar(select(Model).where(Model.upstream_source == source))

    def revision(self, revision_id: uuid.UUID) -> ModelRevision | None:
        return self.session.get(ModelRevision, revision_id)

    def revision_by_commit(self, model_id: uuid.UUID, commit: str) -> ModelRevision | None:
        return self.session.scalar(
            select(ModelRevision).where(
                ModelRevision.model_id == model_id,
                ModelRevision.resolved_commit_sha == commit,
            )
        )

    def page_revisions(
        self, model_id: uuid.UUID, *, page: int, page_size: int
    ) -> tuple[list[ModelRevision], int]:
        filters = ModelRevision.model_id == model_id
        total = int(
            self.session.scalar(
                select(func.count()).select_from(ModelRevision).where(filters)
            )
            or 0
        )
        items = list(
            self.session.scalars(
                select(ModelRevision)
                .where(filters)
                .order_by(ModelRevision.discovered_at.desc(), ModelRevision.id.asc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        return items, total

    def artifact(self, artifact_id: uuid.UUID) -> ModelArtifact | None:
        return self.session.scalar(
            select(ModelArtifact)
            .where(ModelArtifact.id == artifact_id)
            .options(selectinload(ModelArtifact.locations))
        )

    def artifact_by_digest(self, revision_id: uuid.UUID, digest: str) -> ModelArtifact | None:
        return self.session.scalar(
            select(ModelArtifact).where(
                ModelArtifact.revision_id == revision_id, ModelArtifact.sha256 == digest
            )
        )

    def page_artifacts(
        self, revision_id: uuid.UUID, *, page: int, page_size: int
    ) -> tuple[list[ModelArtifact], int]:
        filters = ModelArtifact.revision_id == revision_id
        total = int(
            self.session.scalar(
                select(func.count()).select_from(ModelArtifact).where(filters)
            )
            or 0
        )
        items = list(
            self.session.scalars(
                select(ModelArtifact)
                .where(filters)
                .options(selectinload(ModelArtifact.locations))
                .order_by(ModelArtifact.filename, ModelArtifact.id.asc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        return items, total

    def derived(self, derived_id: uuid.UUID) -> DerivedArtifact | None:
        return self.session.scalar(
            select(DerivedArtifact)
            .where(DerivedArtifact.id == derived_id)
            .options(
                selectinload(DerivedArtifact.source_artifacts),
                selectinload(DerivedArtifact.locations),
            )
        )

    def page_derived_artifacts(
        self, revision_id: uuid.UUID, *, page: int, page_size: int
    ) -> tuple[list[DerivedArtifact], int]:
        filters = DerivedArtifact.revision_id == revision_id
        total = int(
            self.session.scalar(
                select(func.count()).select_from(DerivedArtifact).where(filters)
            )
            or 0
        )
        items = list(
            self.session.scalars(
                select(DerivedArtifact)
                .where(filters)
                .options(
                    selectinload(DerivedArtifact.source_artifacts),
                    selectinload(DerivedArtifact.locations),
                )
                .order_by(DerivedArtifact.filename, DerivedArtifact.id.asc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        return items, total

    def derived_sources(self, derived_id: uuid.UUID) -> list[DerivedArtifactSource]:
        return list(
            self.session.scalars(
                select(DerivedArtifactSource)
                .where(DerivedArtifactSource.derived_artifact_id == derived_id)
                .order_by(DerivedArtifactSource.ordinal)
            )
        )

    def storage_root(self, root_id: uuid.UUID) -> StorageRoot | None:
        return self.session.get(StorageRoot, root_id)

    def storage_roots(self, node_id: uuid.UUID | None = None) -> list[StorageRoot]:
        query = select(StorageRoot).order_by(StorageRoot.name)
        if node_id:
            query = query.where(StorageRoot.compute_node_id == node_id)
        return list(self.session.scalars(query))

    def location(self, location_id: uuid.UUID) -> ArtifactLocation | None:
        return self.session.get(ArtifactLocation, location_id)

    def add(self, entity: T) -> T:
        self.session.add(entity)
        self.session.flush()
        return entity

    def dependencies(self, resource_type: str, resource_id: uuid.UUID) -> list[dict[str, str]]:
        dependencies: list[dict[str, str]] = []
        if resource_type in {"model", "model_revision"}:
            for entity, relation, column in (
                (ModelUpdateWatch, "update_tracking_baseline",
                 ModelUpdateWatch.model_id if resource_type == "model"
                 else ModelUpdateWatch.baseline_revision_id),
                (ModelUpdateNotice, "update_candidate_history",
                 ModelUpdateNotice.model_id if resource_type == "model"
                 else ModelUpdateNotice.candidate_revision_id),
            ):
                dependencies.extend(
                    {"resource_type": "model_update_watch" if entity is ModelUpdateWatch
                     else "model_update_notice", "resource_id": str(item), "relation": relation}
                    for item in self.session.scalars(select(entity.id).where(column == resource_id))
                )
        if resource_type == "model":
            ids = self.session.scalars(
                select(ModelRevision.id).where(ModelRevision.model_id == resource_id)
            )
            dependencies.extend(
                {
                    "resource_type": "model_revision",
                    "resource_id": str(item),
                    "relation": "revision",
                }
                for item in ids
            )
        elif resource_type == "model_revision":
            ids = self.session.scalars(
                select(ModelArtifact.id).where(ModelArtifact.revision_id == resource_id)
            )
            dependencies.extend(
                {
                    "resource_type": "model_artifact",
                    "resource_id": str(item),
                    "relation": "artifact",
                }
                for item in ids
            )
            derived_ids = self.session.scalars(
                select(DerivedArtifact.id).where(DerivedArtifact.revision_id == resource_id)
            )
            dependencies.extend(
                {
                    "resource_type": "derived_artifact",
                    "resource_id": str(item),
                    "relation": "derived",
                }
                for item in derived_ids
            )
        elif resource_type == "model_artifact":
            links = self.session.scalars(
                select(DerivedArtifactSource.derived_artifact_id).where(
                    DerivedArtifactSource.source_artifact_id == resource_id
                )
            )
            dependencies.extend(
                {
                    "resource_type": "derived_artifact",
                    "resource_id": str(item),
                    "relation": "source",
                }
                for item in links
            )
            locations = self.session.scalars(
                select(ArtifactLocation.id).where(ArtifactLocation.artifact_id == resource_id)
            )
            dependencies.extend(
                {
                    "resource_type": "artifact_location",
                    "resource_id": str(item),
                    "relation": "location",
                }
                for item in locations
            )
            artifact = self.session.get(ModelArtifact, resource_id)
            if artifact:
                profiles = self.session.scalars(
                    select(RuntimeProfile.id).where(
                        RuntimeProfile.artifact_sha256 == artifact.sha256
                    )
                )
                dependencies.extend(
                    {
                        "resource_type": "runtime_profile",
                        "resource_id": str(item),
                        "relation": "digest",
                    }
                    for item in profiles
                )
        elif resource_type == "derived_artifact":
            sources = self.session.scalars(
                select(DerivedArtifactSource.source_artifact_id).where(
                    DerivedArtifactSource.derived_artifact_id == resource_id
                )
            )
            dependencies.extend(
                {
                    "resource_type": "model_artifact",
                    "resource_id": str(item),
                    "relation": "source_lineage",
                }
                for item in sources
            )
            locations = self.session.scalars(
                select(ArtifactLocation.id).where(
                    ArtifactLocation.derived_artifact_id == resource_id
                )
            )
            dependencies.extend(
                {
                    "resource_type": "artifact_location",
                    "resource_id": str(item),
                    "relation": "location",
                }
                for item in locations
            )
        elif resource_type == "storage_root":
            locations = self.session.scalars(
                select(ArtifactLocation.id).where(ArtifactLocation.storage_root_id == resource_id)
            )
            dependencies.extend(
                {
                    "resource_type": "artifact_location",
                    "resource_id": str(item),
                    "relation": "location",
                }
                for item in locations
            )
        return dependencies
