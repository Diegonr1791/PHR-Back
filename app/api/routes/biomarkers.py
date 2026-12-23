from fastapi import APIRouter, Depends, status

from app.api.deps import CurrentUser, DbSession
from app.core.csrf import require_csrf
from app.schemas.biomarkers import BiomarkerCreateRequest, BiomarkerRow
from app.services import biomarkers as biomarkers_service

router = APIRouter(prefix="/biomarkers", tags=["biomarkers"], dependencies=[Depends(require_csrf)])


@router.get("")
async def list_biomarkers(user: CurrentUser, db: DbSession) -> list[BiomarkerRow]:
    """El catálogo general y los análisis propios, para asignar o agregar un valor."""
    biomarkers = await biomarkers_service.list_biomarkers(db, user)
    return [BiomarkerRow.model_validate(biomarker) for biomarker in biomarkers]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_biomarker(
    body: BiomarkerCreateRequest, user: CurrentUser, db: DbSession
) -> BiomarkerRow:
    """Agrega un análisis propio. Nadie más lo ve."""
    return BiomarkerRow.model_validate(await biomarkers_service.create_biomarker(db, user, body))
