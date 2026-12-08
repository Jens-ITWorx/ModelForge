from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from modelforge_api import __version__
from modelforge_api.api.authorization import require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.enums import HealthStatus
from modelforge_api.domain.release import (
    CURRENT_AGENT_PROTOCOL_VERSION,
    MINIMUM_POSTGRES_MAJOR,
    MINIMUM_UPGRADE_SOURCE,
    PRODUCT_NAME,
    RELEASE_CHANNEL,
    SUPPORTED_AGENT_PROTOCOL_VERSIONS,
    SUPPORTED_SCHEMA_REVISIONS,
    TARGET_SCHEMA_REVISION,
    build_identity,
)
from modelforge_api.domain.schemas import (
    HealthResponse,
    ReadinessResponse,
    ReleaseCompatibility,
    ReleaseInfo,
    SystemMetadata,
)
from modelforge_api.persistence.models import CapabilityDeployment
from modelforge_api.services.manifest_registry import ManifestRegistry, get_manifest_registry
from modelforge_api.settings import Settings, get_settings

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.get("/health/live", response_model=HealthResponse)
def liveness() -> HealthResponse:
    return HealthResponse(version=__version__)


@router.get("/health/ready", response_model=ReadinessResponse)
def readiness(registry: ManifestRegistry = Depends(get_manifest_registry)) -> ReadinessResponse:
    registry.capabilities()
    registry.projects()
    registry.candidates()
    registry.benchmarks()
    registry.policies()
    return ReadinessResponse(
        status=HealthStatus.HEALTHY,
        checks={"manifests": HealthStatus.HEALTHY},
        version=__version__,
    )


@router.get(
    "/system",
    response_model=SystemMetadata,
    dependencies=[Depends(require_viewer)],
)
def system_metadata(
    settings: Settings = Depends(get_settings),
    session: Session = Depends(get_session),
) -> SystemMetadata:
    production_count = int(
        session.scalar(
            select(func.count(CapabilityDeployment.id)).where(
                CapabilityDeployment.status == "stable",
                CapabilityDeployment.production.is_(True),
            )
        )
        or 0
    )
    return SystemMetadata(
        name=PRODUCT_NAME,
        version=__version__,
        environment=settings.env,
        release_channel=RELEASE_CHANNEL,
        production_inference_available=production_count > 0,
    )


@router.get("/version", response_model=ReleaseInfo)
def release_info(settings: Settings = Depends(get_settings)) -> ReleaseInfo:
    """Build identity and compatibility for the running process.

    Unauthenticated on purpose: an operator diagnosing a deployment needs to know which build is
    answering before they have credentials for it, and everything here is already implied by the
    image they are running. Nothing configuration-derived or sensitive is exposed.
    """

    identity = build_identity(
        source_commit=settings.build_commit,
        built_at=settings.build_timestamp,
        image_digest=settings.build_image_digest,
    )
    return ReleaseInfo(
        name=PRODUCT_NAME,
        version=identity.version,
        release_channel=identity.channel,
        source_commit=identity.source_commit,
        built_at=identity.built_at,
        image_digest=identity.image_digest,
        compatibility=ReleaseCompatibility(
            schema_revision=TARGET_SCHEMA_REVISION,
            supported_schema_revisions=list(SUPPORTED_SCHEMA_REVISIONS),
            agent_protocol_version=CURRENT_AGENT_PROTOCOL_VERSION,
            supported_agent_protocol_versions=list(SUPPORTED_AGENT_PROTOCOL_VERSIONS),
            minimum_upgrade_source=MINIMUM_UPGRADE_SOURCE,
            minimum_postgres_major=MINIMUM_POSTGRES_MAJOR,
        ),
    )
