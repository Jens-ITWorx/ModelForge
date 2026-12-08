from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Admin, Operator, Viewer, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.configuration import (
    ConfigurationApplied,
    ConfigurationApply,
    ConfigurationCatalogResponse,
    ConfigurationChange,
    ConfigurationExport,
    ConfigurationImport,
    ConfigurationPreview,
    ConfigurationProposal,
    ConfigurationRevisionResponse,
    ConfigurationRollback,
)
from modelforge_api.domain.secret_slots import (
    SecretSlotCatalog,
    SecretSlotMetadata,
    SecretSlotRevoke,
    SecretSlotSet,
    SecretSlotVersionRequest,
)
from modelforge_api.services.audit import AuditContext
from modelforge_api.services.configuration import build_configuration_catalog
from modelforge_api.services.configuration_changes import (
    ConfigurationService,
    resolved_configuration,
)
from modelforge_api.services.secret_slots import SecretSlotService
from modelforge_api.settings import Settings, get_settings

router = APIRouter(
    prefix="/api/v1/configuration",
    tags=["configuration"],
    dependencies=[Depends(require_viewer)],
)
Database = Annotated[Session, Depends(get_session)]
RuntimeSettings = Annotated[Settings, Depends(get_settings)]


def get_configuration_service(
    session: Database,
    settings: RuntimeSettings,
    principal: Viewer,
    request: Request,
) -> ConfigurationService:
    return ConfigurationService(
        session,
        settings,
        AuditContext(
            actor_type="operator",
            actor_id=principal.subject,
            correlation_id=request.state.correlation_id,
        ),
    )


Service = Annotated[ConfigurationService, Depends(get_configuration_service)]


@router.get("/settings", response_model=ConfigurationCatalogResponse)
def configuration_settings(
    session: Database,
    settings: RuntimeSettings,
) -> ConfigurationCatalogResponse:
    revision, overrides, effective = resolved_configuration(session, settings)
    return build_configuration_catalog(
        effective,
        revision=revision,
        overrides=overrides,
    )


@router.post("/preview", response_model=ConfigurationPreview)
def configuration_preview(
    body: ConfigurationChange, service: Service, _principal: Operator
) -> ConfigurationPreview:
    return service.preview(body)


@router.post("/apply", response_model=ConfigurationApplied)
def configuration_apply(
    body: ConfigurationApply, service: Service, _principal: Admin
) -> ConfigurationApplied:
    return service.apply(body)


@router.get("/history", response_model=list[ConfigurationRevisionResponse])
def configuration_history(
    service: Service, limit: Annotated[int, Query(ge=1, le=100)] = 30
) -> list[ConfigurationRevisionResponse]:
    return service.history(limit)


@router.post("/revisions/{revision}/preview", response_model=ConfigurationProposal)
def configuration_rollback_preview(
    revision: Annotated[int, Path(ge=0)],
    body: ConfigurationRollback,
    service: Service,
    _principal: Operator,
) -> ConfigurationProposal:
    change = service.rollback_change(revision, body.expected_revision)
    return ConfigurationProposal(change=change, preview=service.preview(change))


@router.get("/export", response_model=ConfigurationExport)
def configuration_export(service: Service) -> ConfigurationExport:
    return service.export()


@router.post("/import/preview", response_model=ConfigurationProposal)
def configuration_import_preview(
    body: ConfigurationImport,
    service: Service,
    _principal: Operator,
) -> ConfigurationProposal:
    change = service.import_change(body)
    return ConfigurationProposal(change=change, preview=service.preview(change))


def secret_slot_service(session: Database, settings: RuntimeSettings, principal: Viewer, request: Request) -> SecretSlotService:
    return SecretSlotService(session, settings, principal, request.state.correlation_id)


Secrets = Annotated[SecretSlotService, Depends(secret_slot_service)]


@router.get("/secret-slots", response_model=SecretSlotCatalog)
def secret_slots(service: Secrets) -> SecretSlotCatalog:
    return service.catalog()


@router.post("/secret-slots/huggingface_control_plane/set", response_model=SecretSlotMetadata)
def secret_slot_set(body: SecretSlotSet, service: Secrets, _admin: Admin) -> SecretSlotMetadata:
    return service.set(body)


@router.post("/secret-slots/huggingface_control_plane/test", response_model=SecretSlotMetadata)
def secret_slot_test(body: SecretSlotVersionRequest, service: Secrets, _admin: Admin) -> SecretSlotMetadata:
    return service.test(body)


@router.post("/secret-slots/huggingface_control_plane/activate", response_model=SecretSlotMetadata)
def secret_slot_activate(body: SecretSlotVersionRequest, service: Secrets, _admin: Admin) -> SecretSlotMetadata:
    return service.activate(body)


@router.post("/secret-slots/huggingface_control_plane/revoke", response_model=SecretSlotMetadata)
def secret_slot_revoke(body: SecretSlotRevoke, service: Secrets, _admin: Admin) -> SecretSlotMetadata:
    return service.revoke(body)
