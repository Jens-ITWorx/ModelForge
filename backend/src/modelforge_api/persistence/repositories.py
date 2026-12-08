from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.services.audit import AuditContext, AuditWriter

from .models import AuditEvent, Base, Model


class Repository[Entity: Base]:
    def __init__(self, session: Session, entity_type: type[Entity]) -> None:
        self.session = session
        self.entity_type = entity_type

    def get(self, entity_id: Any) -> Entity | None:
        return self.session.get(self.entity_type, entity_id)

    def list(self) -> list[Entity]:
        return list(self.session.scalars(select(self.entity_type)))

    def add(self, entity: Entity) -> Entity:
        self.session.add(entity)
        self.session.flush()
        return entity


class ModelRepository(Repository[Model]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, Model)


class AuditRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def append(
        self,
        *,
        correlation_id: str,
        actor_type: str,
        actor_id: str,
        action: str,
        resource_type: str,
        resource_id: str | None,
        outcome: str,
        details: dict[str, Any] | None = None,
    ) -> AuditEvent:
        return AuditWriter(
            self.session,
            context=AuditContext(
                correlation_id=correlation_id,
                actor_type=actor_type,
                actor_id=actor_id,
            ),
        ).write(
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            details=details or {},
        )
