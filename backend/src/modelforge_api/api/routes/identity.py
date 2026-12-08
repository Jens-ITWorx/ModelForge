from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Admin, PrincipalRole, Viewer
from modelforge_api.db import get_session
from modelforge_api.domain.managed_identity import (
    ManagedIdentityChange,
    ManagedIdentityCreate,
    ManagedIdentityIssued,
    ManagedIdentityList,
    ManagedIdentityResult,
    ManagedIdentityRevoke,
    ManagedIdentityRotate,
)
from modelforge_api.services.operator_identities import ManagedIdentityService
from modelforge_api.settings import Settings, get_settings

router = APIRouter(prefix="/api/v1/operator", tags=["operator-identity"])


class CurrentOperator(BaseModel):
    subject: str
    role: PrincipalRole
    authentication_method: str
    credential_id: str | None
    credential_expires_at: datetime | None
    server_time: datetime
    console_lock_after_seconds: Literal[900] = 900


@router.get("/identity", response_model=CurrentOperator)
def current_operator(principal: Viewer) -> CurrentOperator:
    return CurrentOperator(
        subject=principal.subject,
        role=principal.role,
        authentication_method=principal.authentication_method,
        credential_id=principal.credential_id,
        credential_expires_at=principal.expires_at,
        server_time=datetime.now(UTC),
    )


def managed_identity_service(
    session: Annotated[Session, Depends(get_session)], principal: Admin, request: Request,
) -> ManagedIdentityService:
    return ManagedIdentityService(session, principal, request.state.correlation_id)


Service = Annotated[ManagedIdentityService, Depends(managed_identity_service)]


@router.get("/managed-identities", response_model=ManagedIdentityList)
def managed_identities(service: Service, _admin: Admin,
                       settings: Annotated[Settings, Depends(get_settings)]) -> ManagedIdentityList:
    return service.list(settings)


@router.post("/managed-identities", response_model=ManagedIdentityIssued, status_code=201)
def create_managed_identity(body: ManagedIdentityCreate, service: Service, _admin: Admin) -> ManagedIdentityIssued:
    return service.create(body)


@router.post("/managed-identities/{slug}/rotate", response_model=ManagedIdentityIssued)
def rotate_managed_identity(slug: str, body: ManagedIdentityRotate, service: Service, _admin: Admin) -> ManagedIdentityIssued:
    return service.rotate(slug, body)


@router.patch("/managed-identities/{slug}", response_model=ManagedIdentityResult)
def change_managed_identity(slug: str, body: ManagedIdentityChange, service: Service, _admin: Admin) -> ManagedIdentityResult:
    return service.change(slug, body)


@router.post("/managed-identities/{slug}/revoke", response_model=ManagedIdentityResult)
def revoke_managed_identity(slug: str, body: ManagedIdentityRevoke, service: Service, _admin: Admin) -> ManagedIdentityResult:
    return service.revoke(slug, body)
