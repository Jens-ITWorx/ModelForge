from typing import Annotated

from fastapi import APIRouter, Depends

from modelforge_api.api.authorization import Admin
from modelforge_api.domain.release import build_identity
from modelforge_api.domain.update_preflight import UpdatePreflight, update_preflight
from modelforge_api.settings import Settings, get_settings

router = APIRouter(prefix="/api/v1/admin/updates", tags=["update-preflight"])


@router.get(
    "/preflight",
    response_model=UpdatePreflight,
)
def read_update_preflight(
    _admin: Admin,
    settings: Annotated[Settings, Depends(get_settings)],
) -> UpdatePreflight:
    """Report local update evidence; schema is the app build target, not the applied DB revision."""

    identity = build_identity(
        source_commit=settings.build_commit,
        built_at=settings.build_timestamp,
        image_digest=settings.build_image_digest,
    )
    return update_preflight(
        version=identity.version,
        channel=identity.channel,
        schema_revision=identity.schema_revision,
        agent_protocol_version=identity.agent_protocol_version,
        source_commit=identity.source_commit,
        built_at=identity.built_at,
        image_digest=identity.image_digest,
    )
