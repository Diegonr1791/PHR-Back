from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession
from app.schemas.biomarkers import Section
from app.schemas.evolution import Evolution
from app.services import evolution as evolution_service

router = APIRouter(prefix="/evolution", tags=["evolution"])


@router.get("")
async def get_evolution(
    user: CurrentUser,
    db: DbSession,
    section: Section = "clinical_chemistry",
    from_date: Annotated[date | None, Query(alias="from")] = None,
) -> Evolution:
    """Cada análisis de la sección con sus valores confirmados, del más viejo al más nuevo."""
    return await evolution_service.get_evolution(db, user, section, from_date)
