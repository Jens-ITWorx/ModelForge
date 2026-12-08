from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from modelforge_api.domain.contracts import BenchmarkRunContract, StrictModel
from modelforge_api.domain.lab import LabTarget


class BenchmarkSuiteResponse(StrictModel):
    id: uuid.UUID
    key: str
    revision: str
    capability: Literal["rag.embedding@1"]
    dataset_revision: str
    definition: dict[str, Any]
    immutable_at: datetime


class BenchmarkRunStartRequest(StrictModel):
    capability: Literal["rag.embedding@1"]
    suite_id: uuid.UUID
    target: LabTarget
    deployment_id: uuid.UUID
    experiment_route_id: uuid.UUID


BenchmarkRunStatus = Literal[
    "accepted",
    "running",
    "cancel_requested",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
]


class BenchmarkRunProgress(StrictModel):
    completed_invocations: int = Field(ge=0)
    total_invocations: int = Field(ge=1)
    active_case: str | None = None


class BenchmarkRunResponse(StrictModel):
    id: uuid.UUID
    capability: Literal["rag.embedding@1"]
    suite_id: uuid.UUID
    capability_deployment_id: uuid.UUID
    status: BenchmarkRunStatus
    contract: BenchmarkRunContract
    target_snapshot: dict[str, Any]
    progress: BenchmarkRunProgress
    results: dict[str, Any]
    failure_code: str | None = None
    cancellation_requested_at: datetime | None = None
    created_at: datetime
    completed_at: datetime | None = None


class BenchmarkRunHistoryPage(StrictModel):
    """A bounded page of actor-scoped benchmark history."""

    runs: list[BenchmarkRunResponse]
    next_cursor: str | None
    limit: int = Field(ge=1, le=100)
