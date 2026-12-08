from pathlib import Path

from sqlalchemy.orm import Session

from modelforge_api.hardware.collectors import (
    NodeIdentityProvider,
    SystemHostCollector,
    build_nvml_collector,
)
from modelforge_api.services.hardware_inventory import HardwareInventoryService
from modelforge_api.settings import Settings


def build_hardware_service(session: Session, settings: Settings) -> HardwareInventoryService:
    host = SystemHostCollector(
        NodeIdentityProvider(
            settings.node_identity_file,
            settings.node_identity,
            force_persisted=settings.node_identity_mode == "persisted",
        ),
        {
            "model_cache": Path(settings.hf_home),
            "artifacts": Path(settings.artifact_root),
            "quarantine": Path(settings.quarantine_root),
        },
    )
    return HardwareInventoryService(session, host, build_nvml_collector())
