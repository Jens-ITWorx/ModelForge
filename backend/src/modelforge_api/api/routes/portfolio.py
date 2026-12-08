from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Operator, Viewer, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.portfolio import (
    PortfolioInventoryResponse,
    PortfolioReconcileRequest,
    PortfolioReconcileResponse,
)
from modelforge_api.services.audit import AuditContext
from modelforge_api.services.portfolio_registry import (
    PortfolioRegistryError,
    PortfolioRegistryService,
)

router = APIRouter(
    prefix="/api/v1/portfolio",
    tags=["portfolio"],
    dependencies=[Depends(require_viewer)],
)


def get_portfolio_registry_service(
    session: Annotated[Session, Depends(get_session)],
) -> PortfolioRegistryService:
    return PortfolioRegistryService(session)


Service = Annotated[PortfolioRegistryService, Depends(get_portfolio_registry_service)]


@router.get("", response_model=PortfolioInventoryResponse)
def portfolio_inventory(service: Service, _viewer: Viewer) -> PortfolioInventoryResponse:
    return service.inventory()


@router.post(
    "/reconcile",
    response_model=PortfolioReconcileResponse,
)
def reconcile_portfolio(
    body: PortfolioReconcileRequest,
    service: Service,
    operator: Operator,
    request: Request,
) -> PortfolioReconcileResponse:
    context = AuditContext(
        actor_type="operator",
        actor_id=operator.subject,
        correlation_id=getattr(request.state, "correlation_id", None),
    )
    try:
        return service.reconcile(body, context)
    except PortfolioRegistryError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
