import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import CurrentUser, DbSession
from app.core.csrf import require_csrf
from app.schemas.medication import (
    MedicationOverview,
    VisitCreateRequest,
    VisitDetail,
    VisitPage,
    VisitUpdateRequest,
)
from app.services import medication as medication_service

router = APIRouter(prefix="/medication", tags=["medication"], dependencies=[Depends(require_csrf)])


@router.get("")
async def get_overview(user: CurrentUser, db: DbSession) -> MedicationOverview:
    """La medicación actual y qué cambió en cada visita."""
    return await medication_service.get_overview(db, user)


@router.get("/visits")
async def list_visits(
    user: CurrentUser,
    db: DbSession,
    deleted: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> VisitPage:
    """Las visitas propias, de la más nueva a la más vieja. Con `deleted=true`, las eliminadas."""
    items, total = await medication_service.list_visits(
        db, user, deleted=deleted, page=page, page_size=page_size
    )
    return VisitPage(items=items, total=total, page=page, page_size=page_size)


@router.post("/visits", status_code=status.HTTP_201_CREATED)
async def create_visit(body: VisitCreateRequest, user: CurrentUser, db: DbSession) -> VisitDetail:
    visit = await medication_service.create_visit(db, user, body)
    return await medication_service.visit_detail(db, visit)


@router.get("/visits/{visit_id}")
async def get_visit(visit_id: uuid.UUID, user: CurrentUser, db: DbSession) -> VisitDetail:
    visit = await medication_service.get_visit(db, user, visit_id)
    return await medication_service.visit_detail(db, visit)


@router.put("/visits/{visit_id}")
async def update_visit(
    visit_id: uuid.UUID, body: VisitUpdateRequest, user: CurrentUser, db: DbSession
) -> VisitDetail:
    """Corrige una visita. Un medicamento guardado que no viene en la lista se da de baja."""
    visit = await medication_service.update_visit(db, user, visit_id, body)
    return await medication_service.visit_detail(db, visit)


@router.post("/visits/{visit_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
async def archive_visit(visit_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    """Elimina la visita. Es una baja lógica: se recupera con `restore`."""
    await medication_service.archive_visit(db, user, visit_id)


@router.post("/visits/{visit_id}/restore")
async def restore_visit(visit_id: uuid.UUID, user: CurrentUser, db: DbSession) -> VisitDetail:
    visit = await medication_service.restore_visit(db, user, visit_id)
    return await medication_service.visit_detail(db, visit)
