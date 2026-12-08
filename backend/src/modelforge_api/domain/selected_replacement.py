"""Read-only, advisory inputs to the existing approved lifecycle workflow."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from modelforge_api.domain.lifecycle_contracts import ServingTransitionSelection


class PreviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReplacementBlocker(PreviewModel):
    code: str
    message: str
    project_binding_id: UUID | None = None


class ReplacementBinding(PreviewModel):
    project_binding_id: UUID
    project_id: UUID
    project_name: str
    comparison_id: UUID | None
    comparison_status: str | None
    eligible: bool


class ReplacementApproval(PreviewModel):
    id: UUID
    approved_by: str
    approved_at: datetime
    evidence_fingerprint: str


class ReplacementPreview(PreviewModel):
    comparison_id: UUID
    capability_contract_id: UUID | None
    current_deployment_id: UUID
    candidate_deployment_id: UUID
    route_generation: int | None
    same_embedding_space: bool
    affected_bindings: list[ReplacementBinding]
    production_approvals: list[ReplacementApproval]
    blockers: list[ReplacementBlocker]
    selection: ServingTransitionSelection | None
    production_validation_required: Literal["SATISFIED"] = "SATISFIED"
    production_promotion_performed: Literal[False] = False
