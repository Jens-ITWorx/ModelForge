import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response, status
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Operator, require_operator
from modelforge_api.api.routes.serving import Service as ServingDependency
from modelforge_api.db import get_session
from modelforge_api.domain.benchmarking import (
    BenchmarkRunResponse,
    BenchmarkRunStartRequest,
    BenchmarkSuiteResponse,
)
from modelforge_api.domain.lab import (
    LabExecutionRunResponse,
    LabExecutionStartRequest,
    LabPreflightRequest,
    LabPreflightResponse,
)
from modelforge_api.services.benchmark_runs import BenchmarkRunService
from modelforge_api.services.lab import LabPreflightService
from modelforge_api.services.lab_runs import LabRunService
from modelforge_api.settings import Settings, get_settings

router = APIRouter(
    prefix="/api/v1/lab", tags=["model-lab"], dependencies=[Depends(require_operator)]
)


def get_lab_service(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> LabPreflightService:
    return LabPreflightService(session, settings)


def get_lab_run_service(serving: ServingDependency) -> LabRunService:
    return LabRunService(serving)


def get_benchmark_run_service(serving: ServingDependency) -> BenchmarkRunService:
    return BenchmarkRunService(serving)


LabRunServiceDependency = Annotated[LabRunService, Depends(get_lab_run_service)]
BenchmarkRunServiceDependency = Annotated[BenchmarkRunService, Depends(get_benchmark_run_service)]


@router.post("/preflight", response_model=LabPreflightResponse)
def preflight(
    request: LabPreflightRequest,
    service: Annotated[LabPreflightService, Depends(get_lab_service)],
) -> LabPreflightResponse:
    """Inspect a bounded LAB request without storing input or starting execution."""
    return service.preflight(request)


@router.post("/runs", response_model=LabExecutionRunResponse, status_code=status.HTTP_202_ACCEPTED)
def start_run(
    request: LabExecutionStartRequest,
    response: Response,
    service: LabRunServiceDependency,
    operator: Operator,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"
        ),
    ],
) -> LabExecutionRunResponse:
    response.headers["Cache-Control"] = "no-store"
    return service.start(request, actor_subject=operator.subject, idempotency_key=idempotency_key)


@router.get("/runs/{run_id}", response_model=LabExecutionRunResponse)
def get_run(
    run_id: uuid.UUID,
    response: Response,
    service: LabRunServiceDependency,
    operator: Operator,
) -> LabExecutionRunResponse:
    response.headers["Cache-Control"] = "no-store"
    return service.get(run_id, actor_subject=operator.subject)


@router.post("/runs/{run_id}/cancel", response_model=LabExecutionRunResponse)
def cancel_run(
    run_id: uuid.UUID,
    response: Response,
    service: LabRunServiceDependency,
    operator: Operator,
) -> LabExecutionRunResponse:
    response.headers["Cache-Control"] = "no-store"
    return service.cancel(run_id, actor_subject=operator.subject)


@router.get("/benchmark-suites", response_model=list[BenchmarkSuiteResponse])
def benchmark_suites(
    response: Response,
    service: BenchmarkRunServiceDependency,
) -> list[BenchmarkSuiteResponse]:
    response.headers["Cache-Control"] = "no-store"
    return service.suites()


@router.get("/benchmark-runs", response_model=list[BenchmarkRunResponse])
def benchmark_history(
    response: Response,
    service: BenchmarkRunServiceDependency,
    operator: Operator,
    limit: int = 50,
    cursor: str | None = None,
) -> list[BenchmarkRunResponse]:
    response.headers["Cache-Control"] = "no-store"
    page = service.list_page(actor_subject=operator.subject, limit=limit, cursor=cursor)
    response.headers["X-Next-Cursor"] = page.next_cursor or ""
    response.headers["Access-Control-Expose-Headers"] = "X-Next-Cursor"
    return page.runs


@router.post(
    "/benchmark-runs",
    response_model=BenchmarkRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_benchmark_run(
    request: BenchmarkRunStartRequest,
    response: Response,
    service: BenchmarkRunServiceDependency,
    operator: Operator,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"
        ),
    ],
) -> BenchmarkRunResponse:
    response.headers["Cache-Control"] = "no-store"
    return service.start(request, actor_subject=operator.subject, idempotency_key=idempotency_key)


@router.get("/benchmark-runs/{run_id}", response_model=BenchmarkRunResponse)
def get_benchmark_run(
    run_id: uuid.UUID,
    response: Response,
    service: BenchmarkRunServiceDependency,
    operator: Operator,
) -> BenchmarkRunResponse:
    response.headers["Cache-Control"] = "no-store"
    return service.get(run_id, actor_subject=operator.subject)


@router.post("/benchmark-runs/{run_id}/cancel", response_model=BenchmarkRunResponse)
def cancel_benchmark_run(
    run_id: uuid.UUID,
    response: Response,
    service: BenchmarkRunServiceDependency,
    operator: Operator,
) -> BenchmarkRunResponse:
    response.headers["Cache-Control"] = "no-store"
    return service.cancel(run_id, actor_subject=operator.subject)
