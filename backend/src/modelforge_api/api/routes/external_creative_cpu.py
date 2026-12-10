from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, status

from modelforge_api.api.authorization import Operator
from modelforge_api.api.routes.serving import Service, _authenticate_capability_client
from modelforge_api.domain.external_creative_cpu import (
    ExternalCpuAllocationAction,
    ExternalCpuAllocationCreate,
    ExternalCpuAllocationList,
    ExternalCpuAllocationReconcile,
    ExternalCpuAllocationResponse,
    ExternalCpuCompletionCreate,
    ExternalCpuCompletionResponse,
    ExternalCpuPoolApproval,
    ExternalCpuPoolList,
    ExternalCpuPoolResponse,
    ExternalCpuResourceApproval,
    ExternalCpuResourceList,
    ExternalCpuResourceResponse,
)
from modelforge_api.persistence.models import ServiceClient
from modelforge_api.services.external_creative_cpu import ExternalCreativeCpuService

router = APIRouter(tags=["creative-cpu-resource-coordination"])


def creative_cpu_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    return _authenticate_capability_client(
        request, service, authorization, "creative.cpu.resource@1"
    )


Client = Annotated[ServiceClient, Depends(creative_cpu_client)]


@router.post(
    "/api/v1/capabilities/creative.cpu.resource@1/allocations",
    response_model=ExternalCpuAllocationResponse,
    status_code=status.HTTP_201_CREATED,
)
def acquire(
    body: ExternalCpuAllocationCreate, service: Service, client: Client
) -> ExternalCpuAllocationResponse:
    return ExternalCreativeCpuService(service.session, service).acquire(body, client)


@router.get(
    "/api/v1/capabilities/creative.cpu.resource@1/allocations/lookup",
    response_model=ExternalCpuAllocationResponse,
)
def allocation_by_idempotency_key(
    service: Service,
    client: Client,
    idempotency_key: Annotated[str, Query(min_length=1, max_length=128)],
) -> ExternalCpuAllocationResponse:
    return ExternalCreativeCpuService(service.session, service).get_by_idempotency_key(
        idempotency_key, client
    )


@router.get(
    "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}",
    response_model=ExternalCpuAllocationResponse,
)
def allocation(
    allocation_id: uuid.UUID, service: Service, client: Client
) -> ExternalCpuAllocationResponse:
    return ExternalCreativeCpuService(service.session, service).get(allocation_id, client)


@router.post(
    "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/heartbeat",
    response_model=ExternalCpuAllocationResponse,
)
def heartbeat(
    allocation_id: uuid.UUID,
    body: ExternalCpuAllocationAction,
    service: Service,
    client: Client,
) -> ExternalCpuAllocationResponse:
    return ExternalCreativeCpuService(service.session, service).heartbeat(
        allocation_id, body.request_id, client
    )


@router.post(
    "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/uncertain",
    response_model=ExternalCpuAllocationResponse,
)
def uncertain(
    allocation_id: uuid.UUID,
    body: ExternalCpuAllocationAction,
    service: Service,
    client: Client,
) -> ExternalCpuAllocationResponse:
    return ExternalCreativeCpuService(service.session, service).mark_uncertain(
        allocation_id, body.request_id, client
    )


@router.post(
    "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/completion",
    response_model=ExternalCpuCompletionResponse,
)
def complete(
    allocation_id: uuid.UUID,
    body: ExternalCpuCompletionCreate,
    service: Service,
    client: Client,
) -> ExternalCpuCompletionResponse:
    return ExternalCreativeCpuService(service.session, service).complete(
        allocation_id, body, client
    )


@router.post(
    "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/release",
    response_model=ExternalCpuAllocationResponse,
)
def release(
    allocation_id: uuid.UUID,
    body: ExternalCpuAllocationAction,
    service: Service,
    client: Client,
) -> ExternalCpuAllocationResponse:
    return ExternalCreativeCpuService(service.session, service).release(
        allocation_id, body.request_id, client
    )


@router.get(
    "/api/v1/capabilities/creative.cpu.resource@1/allocations/{allocation_id}/completion",
    response_model=ExternalCpuCompletionResponse,
)
def completion_readback(
    allocation_id: uuid.UUID, service: Service, client: Client
) -> ExternalCpuCompletionResponse:
    return ExternalCreativeCpuService(service.session, service).get_completion(allocation_id, client)


@router.put(
    "/api/v1/operator/creative-cpu-resource/pools",
    response_model=ExternalCpuPoolResponse,
)
def configure_pool(
    body: ExternalCpuPoolApproval, service: Service, operator: Operator
) -> ExternalCpuPoolResponse:
    return ExternalCreativeCpuService(service.session, service).upsert_pool(
        body, operator.subject
    )


@router.get(
    "/api/v1/operator/creative-cpu-resource/pools",
    response_model=ExternalCpuPoolList,
)
def operator_pools(
    service: Service, _operator: Operator, limit: int = 50, offset: int = 0
) -> ExternalCpuPoolList:
    return ExternalCreativeCpuService(service.session, service).list_pools(
        min(max(limit, 1), 200), max(offset, 0)
    )


@router.put(
    "/api/v1/operator/creative-cpu-resource/resources",
    response_model=ExternalCpuResourceResponse,
)
def configure_resource(
    body: ExternalCpuResourceApproval, service: Service, operator: Operator
) -> ExternalCpuResourceResponse:
    return ExternalCreativeCpuService(service.session, service).upsert_resource(
        body, operator.subject
    )


@router.get(
    "/api/v1/operator/creative-cpu-resource/resources",
    response_model=ExternalCpuResourceList,
)
def operator_resources(
    service: Service,
    _operator: Operator,
    project_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ExternalCpuResourceList:
    return ExternalCreativeCpuService(service.session, service).list_resources(
        project_id, min(max(limit, 1), 200), max(offset, 0)
    )


@router.get(
    "/api/v1/operator/creative-cpu-resource/allocations",
    response_model=ExternalCpuAllocationList,
)
def operator_allocations(
    service: Service,
    _operator: Operator,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ExternalCpuAllocationList:
    if state not in {None, "granted", "queued", "blocked", "uncertain", "released"}:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail="unsupported allocation state")
    return ExternalCreativeCpuService(service.session, service).list_allocations(
        state, min(max(limit, 1), 200), max(offset, 0)
    )


@router.post(
    "/api/v1/operator/creative-cpu-resource/allocations/{allocation_id}/reconcile",
    response_model=ExternalCpuAllocationResponse,
)
def reconcile_allocation(
    allocation_id: uuid.UUID,
    body: ExternalCpuAllocationReconcile,
    service: Service,
    operator: Operator,
) -> ExternalCpuAllocationResponse:
    return ExternalCreativeCpuService(service.session, service).reconcile(
        allocation_id, body.action, body.reason, operator.subject
    )
