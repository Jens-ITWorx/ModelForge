from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status

from modelforge_api.api.authorization import Operator
from modelforge_api.api.routes.agent import AgentIdentity
from modelforge_api.api.routes.serving import Service, _authenticate_capability_client
from modelforge_api.domain.external_creative import (
    ExternalAllocationAction,
    ExternalAllocationCreate,
    ExternalAllocationList,
    ExternalAllocationReconcile,
    ExternalAllocationResponse,
    ExternalCreativeDemand,
    ExternalProfileObservation,
    ExternalResourceApproval,
    ExternalResourceList,
    ExternalResourceResponse,
)
from modelforge_api.persistence.models import ServiceClient
from modelforge_api.services.external_creative import ExternalCreativeService

router = APIRouter(tags=["creative-resource-coordination"])


def creative_client(
    request: Request,
    service: Service,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ServiceClient:
    return _authenticate_capability_client(request, service, authorization, "creative.resource@1")


Client = Annotated[ServiceClient, Depends(creative_client)]


@router.post(
    "/api/v1/capabilities/creative.resource@1/allocations",
    response_model=ExternalAllocationResponse,
    status_code=status.HTTP_201_CREATED,
)
def acquire(
    body: ExternalAllocationCreate, service: Service, client: Client
) -> ExternalAllocationResponse:
    return ExternalCreativeService(service.session, service).acquire(body, client)


@router.get(
    "/api/v1/capabilities/creative.resource@1/allocations/{allocation_id}",
    response_model=ExternalAllocationResponse,
)
def allocation(
    allocation_id: uuid.UUID, service: Service, client: Client
) -> ExternalAllocationResponse:
    return ExternalCreativeService(service.session, service).get(allocation_id, client)


def _action(
    allocation_id: uuid.UUID,
    body: ExternalAllocationAction,
    action: str,
    service: Service,
    client: ServiceClient,
) -> ExternalAllocationResponse:
    return ExternalCreativeService(service.session, service).action(
        allocation_id,
        body.request_id,
        action,
        client,
        body.observed_peak_vram_bytes,
        body.attestation,
    )


@router.get(
    "/api/v1/agent/external-creative/demand",
    response_model=ExternalCreativeDemand,
)
def demand(service: Service, identity: AgentIdentity) -> ExternalCreativeDemand:
    _credential, node = identity
    return ExternalCreativeService(service.session, service).demand(node.id)


@router.post(
    "/api/v1/capabilities/creative.resource@1/allocations/{allocation_id}/heartbeat",
    response_model=ExternalAllocationResponse,
)
def heartbeat(
    allocation_id: uuid.UUID, body: ExternalAllocationAction, service: Service, client: Client
) -> ExternalAllocationResponse:
    return _action(allocation_id, body, "heartbeat", service, client)


@router.post(
    "/api/v1/capabilities/creative.resource@1/allocations/{allocation_id}/attest",
    response_model=ExternalAllocationResponse,
)
def attest(
    allocation_id: uuid.UUID, body: ExternalAllocationAction, service: Service, client: Client
) -> ExternalAllocationResponse:
    return _action(allocation_id, body, "attest", service, client)


@router.post(
    "/api/v1/capabilities/creative.resource@1/allocations/{allocation_id}/release",
    response_model=ExternalAllocationResponse,
)
def release(
    allocation_id: uuid.UUID, body: ExternalAllocationAction, service: Service, client: Client
) -> ExternalAllocationResponse:
    return _action(allocation_id, body, "release", service, client)


@router.post(
    "/api/v1/capabilities/creative.resource@1/allocations/{allocation_id}/uncertain",
    response_model=ExternalAllocationResponse,
)
def uncertain(
    allocation_id: uuid.UUID, body: ExternalAllocationAction, service: Service, client: Client
) -> ExternalAllocationResponse:
    return _action(allocation_id, body, "uncertain", service, client)


@router.post(
    "/api/v1/capabilities/creative.resource@1/profiles/observations",
    response_model=ExternalResourceResponse,
)
def observe_profile(
    body: ExternalProfileObservation, service: Service, client: Client
) -> ExternalResourceResponse:
    return ExternalCreativeService(service.session, service).observe(body, client)


@router.put(
    "/api/v1/operator/creative-resource/resources",
    response_model=ExternalResourceResponse,
)
def configure_resource(
    body: ExternalResourceApproval, service: Service, operator: Operator
) -> ExternalResourceResponse:
    return ExternalCreativeService(service.session, service).upsert_resource(body, operator.subject)


@router.get(
    "/api/v1/operator/creative-resource/resources",
    response_model=ExternalResourceList,
)
def operator_resources(
    service: Service,
    _operator: Operator,
    project_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ExternalResourceList:
    return ExternalCreativeService(service.session, service).list_resources(
        project_id,
        min(max(limit, 1), 200),
        max(offset, 0),
    )


@router.get(
    "/api/v1/operator/creative-resource/allocations",
    response_model=ExternalAllocationList,
)
def operator_allocations(
    service: Service,
    _operator: Operator,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ExternalAllocationList:
    if state not in {None, "granted", "queued", "blocked", "uncertain", "released"}:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail="unsupported allocation state")
    return ExternalCreativeService(service.session, service).list_allocations(
        state, min(max(limit, 1), 200), max(offset, 0)
    )


@router.post(
    "/api/v1/operator/creative-resource/allocations/{allocation_id}/reconcile",
    response_model=ExternalAllocationResponse,
)
def reconcile_allocation(
    allocation_id: uuid.UUID,
    body: ExternalAllocationReconcile,
    service: Service,
    operator: Operator,
) -> ExternalAllocationResponse:
    return ExternalCreativeService(service.session, service).reconcile(
        allocation_id,
        body.action,
        body.reason,
        operator.subject,
    )
