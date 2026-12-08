"""Read-only evidence contract for planning a ModelForge release update."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

EvidenceStatus = Literal["KNOWN", "UNKNOWN"]


class UpdateEvidence(BaseModel):
    status: EvidenceStatus
    value: str | bool | None = None
    reason: str | None = None


class CurrentRelease(BaseModel):
    version: str
    channel: str
    schema_revision: str = Field(
        description="Schema target advertised by this application build; not the applied database revision."
    )
    agent_protocol_version: int


class ApprovedRelease(BaseModel):
    status: Literal["UNKNOWN"] = "UNKNOWN"
    version: str | None = None
    notes: UpdateEvidence
    schema_revision: UpdateEvidence


class BuildProvenance(BaseModel):
    status: Literal["AVAILABLE", "UNKNOWN"]
    source_commit: str | None = None
    built_at: str | None = None
    image_digest: str | None = None
    reason: str | None = None


class UpdateImpact(BaseModel):
    schema_impact: UpdateEvidence = Field(alias="schema")
    breaking: UpdateEvidence


class BackupRequirement(BaseModel):
    required: UpdateEvidence


class UpdateExecution(BaseModel):
    available: Literal[False] = False
    control: Literal["HUMAN_CONTROLLED"] = "HUMAN_CONTROLLED"


class UpdatePreflight(BaseModel):
    observed_at: datetime
    status: Literal["INCOMPLETE"] = "INCOMPLETE"
    read_only: Literal[True] = True
    current: CurrentRelease
    approved: ApprovedRelease
    impact: UpdateImpact
    backup: BackupRequirement
    provenance: dict[Literal["current", "approved"], BuildProvenance]
    execution: UpdateExecution


def update_preflight(
    *,
    version: str,
    channel: str,
    schema_revision: str,
    agent_protocol_version: int,
    source_commit: str | None,
    built_at: str | None,
    image_digest: str | None,
) -> UpdatePreflight:
    """Build a plan view from local release identity without probing or mutating other systems."""

    provenance_complete = all((source_commit, built_at, image_digest))
    provenance_status: Literal["AVAILABLE", "UNKNOWN"] = "AVAILABLE" if provenance_complete else "UNKNOWN"
    unknown_reason = "No approved update metadata is configured; this value is not inferred."

    return UpdatePreflight(
        observed_at=datetime.now(UTC),
        current=CurrentRelease(
            version=version,
            channel=channel,
            schema_revision=schema_revision,
            agent_protocol_version=agent_protocol_version,
        ),
        approved=ApprovedRelease(
            notes=UpdateEvidence(status="UNKNOWN", reason=unknown_reason),
            schema_revision=UpdateEvidence(status="UNKNOWN", reason=unknown_reason),
        ),
        impact=UpdateImpact(
            schema=UpdateEvidence(status="UNKNOWN", reason=unknown_reason),
            breaking=UpdateEvidence(status="UNKNOWN", reason=unknown_reason),
        ),
        backup=BackupRequirement(
            required=UpdateEvidence(status="UNKNOWN", reason=unknown_reason),
        ),
        provenance={
            "current": BuildProvenance(
                status=provenance_status,
                source_commit=source_commit,
                built_at=built_at,
                image_digest=image_digest,
                reason=None if provenance_complete else "One or more build provenance fields are unavailable.",
            ),
            "approved": BuildProvenance(status="UNKNOWN", reason=unknown_reason),
        },
        execution=UpdateExecution(),
    )
