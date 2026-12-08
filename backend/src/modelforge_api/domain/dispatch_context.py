"""Internal trusted scheduler identity; this is not an authorization or public input contract."""
from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

DispatchPriority = Literal["production", "interactive", "background", "benchmark", "lab"]


class DispatchContext(BaseModel):
    """Identifiers only, constructed after gateway authentication or operator admission.

    An operator context does not grant permission to run a candidate. The eventual caller must
    independently admit the exact target and persist its operation before using this context.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    actor_kind: Literal["service_client", "operator"]
    actor_id: str = Field(min_length=1, max_length=128)
    lease_owner: str = Field(min_length=1, max_length=255)
    workload_priority: DispatchPriority
    service_client_id: UUID | None = None
    operation_id: UUID | None = None

    @model_validator(mode="after")
    def coherent_identity(self) -> DispatchContext:
        if self.actor_kind == "service_client":
            if (self.service_client_id is None or self.actor_id != str(self.service_client_id)
                    or self.operation_id is not None or self.workload_priority == "lab"):
                raise ValueError("service dispatch requires its exact client identity and configured priority")
        elif (self.service_client_id is not None or self.operation_id is None
              or self.workload_priority != "lab" or self.lease_owner != f"operator:{self.actor_id}"):
            raise ValueError("operator dispatch requires a persisted operation and fixed lab priority")
        return self

    @classmethod
    def for_service_client(cls, client_id: UUID, name: str, priority: str) -> DispatchContext:
        """Priority is read from the authenticated persisted client, never the request body."""
        return cls.model_validate({"actor_kind": "service_client", "actor_id": str(client_id),
            "lease_owner": name, "service_client_id": client_id, "workload_priority": priority})

    @classmethod
    def for_operator(cls, subject: str, operation_id: UUID) -> DispatchContext:
        return cls(actor_kind="operator", actor_id=subject, lease_owner=f"operator:{subject}",
                   workload_priority="lab", operation_id=operation_id)

    def provenance(self) -> dict[str, str | None]:
        return {"actor_kind": self.actor_kind, "actor_id": self.actor_id,
                "service_client_id": str(self.service_client_id) if self.service_client_id else None,
                "operation_id": str(self.operation_id) if self.operation_id else None,
                "workload_priority": self.workload_priority}
