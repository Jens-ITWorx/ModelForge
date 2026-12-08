import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import require_operator, require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.hardware import AcceleratorState, HardwareState, NodeState
from modelforge_api.services.hardware_factory import build_hardware_service
from modelforge_api.services.hardware_inventory import HardwareInventoryService, HardwareRefreshBusy
from modelforge_api.settings import Settings, get_settings

router = APIRouter(
    prefix="/api/v1/hardware", tags=["hardware"], dependencies=[Depends(require_viewer)]
)


def get_hardware_service(
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> HardwareInventoryService:
    return build_hardware_service(session, settings)


Service = Annotated[HardwareInventoryService, Depends(get_hardware_service)]


@router.get("", response_model=HardwareState)
def hardware_overview(service: Service) -> HardwareState:
    return service.state()


@router.get("/nodes", response_model=list[NodeState])
def list_nodes(service: Service) -> list[NodeState]:
    return service.state().nodes


@router.get("/nodes/{node_id}", response_model=NodeState)
def get_node(node_id: uuid.UUID, service: Service) -> NodeState:
    node = next((item for item in service.state().nodes if item.id == str(node_id)), None)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="compute node not found")
    return node


@router.get("/accelerators", response_model=list[AcceleratorState])
def list_accelerators(service: Service) -> list[AcceleratorState]:
    return [accelerator for node in service.state().nodes for accelerator in node.accelerators]


@router.get("/accelerators/{accelerator_id}", response_model=AcceleratorState)
def get_accelerator(accelerator_id: uuid.UUID, service: Service) -> AcceleratorState:
    accelerator = next(
        (
            item
            for node in service.state().nodes
            for item in node.accelerators
            if item.id == str(accelerator_id)
        ),
        None,
    )
    if accelerator is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="accelerator not found")
    return accelerator


@router.post(
    "/refresh",
    response_model=HardwareState,
    dependencies=[Depends(require_operator)],
)
def refresh_hardware(service: Service) -> HardwareState:
    try:
        return service.refresh()
    except HardwareRefreshBusy as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"hardware inventory failed: {type(exc).__name__}",
        ) from exc
