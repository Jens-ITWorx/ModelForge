from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import require_viewer
from modelforge_api.db import get_session
from modelforge_api.domain.selected_replacement import ReplacementPreview
from modelforge_api.services.selected_replacement import SelectedReplacementService

router = APIRouter(prefix="/api/v1/selected-model-comparisons", tags=["selected-model-comparisons"])


@router.get("/{comparison_id}/replacement-preview", response_model=ReplacementPreview,
            dependencies=[Depends(require_viewer)])
def preview(comparison_id: UUID, response: Response,
            session: Annotated[Session, Depends(get_session)]) -> ReplacementPreview:
    response.headers["Cache-Control"] = "no-store"
    return SelectedReplacementService(session).preview(comparison_id)
