from __future__ import annotations

import uuid
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import (
    Accelerator,
    AcceleratorTelemetryLatest,
    ComputeNode,
    HardwareInventoryRun,
    HostTelemetryLatest,
    NodeCredential,
    NodeEnrollment,
    StorageVolumeState,
)

T = TypeVar("T")


class HardwareRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def node_by_key(self, key: str) -> ComputeNode | None:
        return self.session.scalar(select(ComputeNode).where(ComputeNode.key == key))

    def node_by_key_for_update(self, key: str) -> ComputeNode | None:
        return self.session.scalar(
            select(ComputeNode).where(ComputeNode.key == key).with_for_update()
        )

    def nodes(self) -> list[ComputeNode]:
        return list(self.session.scalars(select(ComputeNode).order_by(ComputeNode.hostname)))

    def node(self, node_id: uuid.UUID) -> ComputeNode | None:
        return self.session.get(ComputeNode, node_id)

    def node_for_update(self, node_id: uuid.UUID) -> ComputeNode | None:
        # Node writers still exclude one another. A serving transaction can
        # verify a foreign key to the unchanged node ID while holding residency.
        return self.session.scalar(
            select(ComputeNode)
            .where(ComputeNode.id == node_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )

    def accelerators(self, node_id: uuid.UUID | None = None) -> list[Accelerator]:
        query = select(Accelerator).order_by(Accelerator.device_index)
        if node_id is not None:
            query = query.where(Accelerator.compute_node_id == node_id)
        return list(self.session.scalars(query))

    def accelerator(self, accelerator_id: uuid.UUID) -> Accelerator | None:
        return self.session.get(Accelerator, accelerator_id)

    def accelerator_by_uuid(self, node_id: uuid.UUID, device_uuid: str) -> Accelerator | None:
        return self.session.scalar(
            select(Accelerator).where(
                Accelerator.compute_node_id == node_id, Accelerator.device_uuid == device_uuid
            )
        )

    def host_telemetry(self, node_id: uuid.UUID) -> HostTelemetryLatest | None:
        return self.session.scalar(
            select(HostTelemetryLatest).where(HostTelemetryLatest.compute_node_id == node_id)
        )

    def accelerator_telemetry(self, accelerator_id: uuid.UUID) -> AcceleratorTelemetryLatest | None:
        return self.session.scalar(
            select(AcceleratorTelemetryLatest).where(
                AcceleratorTelemetryLatest.accelerator_id == accelerator_id
            )
        )

    def storage(self, node_id: uuid.UUID) -> list[StorageVolumeState]:
        return list(
            self.session.scalars(
                select(StorageVolumeState)
                .where(StorageVolumeState.compute_node_id == node_id)
                .order_by(StorageVolumeState.purpose)
            )
        )

    def storage_by_key(
        self, node_id: uuid.UUID, purpose: str, path: str
    ) -> StorageVolumeState | None:
        return self.session.scalar(
            select(StorageVolumeState).where(
                StorageVolumeState.compute_node_id == node_id,
                StorageVolumeState.purpose == purpose,
                StorageVolumeState.path == path,
            )
        )

    def latest_run(self) -> HardwareInventoryRun | None:
        return self.session.scalar(
            select(HardwareInventoryRun).order_by(HardwareInventoryRun.started_at.desc()).limit(1)
        )

    def enrollment(self, enrollment_id: uuid.UUID) -> NodeEnrollment | None:
        return self.session.get(NodeEnrollment, enrollment_id)

    def enrollment_by_hash(self, token_hash: str) -> NodeEnrollment | None:
        return self.session.scalar(
            select(NodeEnrollment).where(NodeEnrollment.token_hash == token_hash)
        )

    def enrollments(self) -> list[NodeEnrollment]:
        return list(
            self.session.scalars(select(NodeEnrollment).order_by(NodeEnrollment.created_at.desc()))
        )

    def credential(self, credential_id: uuid.UUID) -> NodeCredential | None:
        return self.session.get(NodeCredential, credential_id)

    def active_credential_for_node(self, node_id: uuid.UUID) -> NodeCredential | None:
        return self.session.scalar(
            select(NodeCredential).where(
                NodeCredential.compute_node_id == node_id,
                NodeCredential.revoked_at.is_(None),
            )
        )

    def add(self, entity: T) -> T:
        self.session.add(entity)
        self.session.flush()
        return entity
