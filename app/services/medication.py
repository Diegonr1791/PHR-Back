"""Medicación por visita médica. Toda consulta filtra por el dueño de la visita."""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doses import compare_doses, medication_key, same_text
from app.core.errors import AppError
from app.models import MedicationItem, MedicationVisit, User
from app.schemas.medication import (
    CurrentMedication,
    MedicationCell,
    MedicationChange,
    MedicationHistory,
    MedicationInput,
    MedicationOverview,
    MedicationRow,
    VisitCreateRequest,
    VisitDetail,
    VisitRef,
    VisitRow,
    VisitUpdateRequest,
)

# Los medicamentos de una visita, por su nombre normalizado.
_Medications = dict[str, MedicationItem]


async def create_visit(db: AsyncSession, user: User, data: VisitCreateRequest) -> MedicationVisit:
    _check(data)
    visit = MedicationVisit(
        user_id=user.id, visit_date=data.visit_date, doctor=data.doctor, notes=data.notes
    )
    db.add(visit)
    await db.flush()
    await _save_items(db, visit, data.medications)
    await db.commit()
    await db.refresh(visit)
    return visit


async def update_visit(
    db: AsyncSession, user: User, visit_id: uuid.UUID, data: VisitUpdateRequest
) -> MedicationVisit:
    visit = await get_visit(db, user, visit_id, lock=True)
    if visit.revision != data.revision:
        raise AppError(status.HTTP_409_CONFLICT, "visit_changed")
    _check(data)
    visit.visit_date = data.visit_date
    visit.doctor = data.doctor
    visit.notes = data.notes
    visit.revision += 1
    await _save_items(db, visit, data.medications)
    await db.commit()
    await db.refresh(visit)
    return visit


async def get_visit(
    db: AsyncSession,
    user: User,
    visit_id: uuid.UUID,
    *,
    lock: bool = False,
    include_deleted: bool = False,
) -> MedicationVisit:
    """Una visita propia. La de otra persona, o una eliminada, responde como inexistente."""
    query = select(MedicationVisit).where(
        MedicationVisit.id == visit_id, MedicationVisit.user_id == user.id
    )
    if not include_deleted:
        query = query.where(MedicationVisit.deleted_at.is_(None))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    visit = await db.scalar(query)
    if visit is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "visit_not_found")
    return visit


async def visit_detail(db: AsyncSession, visit: MedicationVisit) -> VisitDetail:
    items = await _items_of(db, [visit.id])
    return VisitDetail(
        id=visit.id,
        visit_date=visit.visit_date,
        doctor=visit.doctor,
        notes=visit.notes,
        revision=visit.revision,
        created_at=visit.created_at,
        updated_at=visit.updated_at,
        medications=[MedicationRow.model_validate(item) for item in items[visit.id]],
    )


async def list_visits(
    db: AsyncSession, user: User, *, deleted: bool, page: int, page_size: int
) -> tuple[list[VisitRow], int]:
    """Una página de visitas, de la más nueva a la más vieja."""
    mine = (
        MedicationVisit.user_id == user.id,
        MedicationVisit.deleted_at.is_not(None)
        if deleted
        else MedicationVisit.deleted_at.is_(None),
    )
    total = await db.scalar(select(func.count()).select_from(MedicationVisit).where(*mine))
    medication_count = (
        select(func.count())
        .select_from(MedicationItem)
        .where(MedicationItem.visit_id == MedicationVisit.id, MedicationItem.deleted_at.is_(None))
        .scalar_subquery()
    )
    rows = await db.execute(
        select(MedicationVisit, medication_count)
        .where(*mine)
        .order_by(
            MedicationVisit.visit_date.desc(),
            MedicationVisit.created_at.desc(),
            MedicationVisit.id.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = [
        VisitRow(
            id=visit.id,
            visit_date=visit.visit_date,
            doctor=visit.doctor,
            medication_count=count,
            created_at=visit.created_at,
            deleted_at=visit.deleted_at,
        )
        for visit, count in rows
    ]
    return items, total or 0


async def archive_visit(db: AsyncSession, user: User, visit_id: uuid.UUID) -> None:
    """Baja lógica: sale de la medicación actual y del historial, y se puede recuperar."""
    visit = await get_visit(db, user, visit_id, lock=True)
    visit.deleted_at = datetime.now(UTC)
    await db.commit()


async def restore_visit(db: AsyncSession, user: User, visit_id: uuid.UUID) -> MedicationVisit:
    visit = await get_visit(db, user, visit_id, lock=True, include_deleted=True)
    if visit.deleted_at is None:
        raise AppError(status.HTTP_409_CONFLICT, "visit_not_deleted")
    visit.deleted_at = None
    await db.commit()
    await db.refresh(visit)
    return visit


async def get_overview(db: AsyncSession, user: User) -> MedicationOverview:
    visits = (
        await db.scalars(
            select(MedicationVisit)
            .where(MedicationVisit.user_id == user.id, MedicationVisit.deleted_at.is_(None))
            # Con dos visitas el mismo día, vale el orden en que se cargaron.
            .order_by(MedicationVisit.visit_date, MedicationVisit.created_at, MedicationVisit.id)
        )
    ).all()
    items = await _items_of(db, [visit.id for visit in visits])
    lists: list[_Medications] = [
        {medication_key(item.name): item for item in items[visit.id]} for visit in visits
    ]
    return MedicationOverview(
        current=[
            CurrentMedication(
                name=item.name,
                dose=item.dose,
                instructions=item.instructions,
                since=_since(key, visits, lists),
            )
            for key, item in (lists[-1] if lists else {}).items()
        ],
        visits=[VisitRef.model_validate(visit) for visit in visits],
        history=[_history(key, lists) for key in _history_order(lists)],
    )


def _history_order(lists: list[_Medications]) -> list[str]:
    """Desde la visita más nueva hacia atrás, cada medicamento la primera vez que aparece."""
    return list(dict.fromkeys(key for medications in reversed(lists) for key in medications))


def _history(key: str, lists: list[_Medications]) -> MedicationHistory:
    found = [medications.get(key) for medications in lists]
    previous = [None, *found[:-1]]
    # El nombre más nuevo: es el que el usuario ve en su lista actual.
    name = next(item.name for item in reversed(found) if item is not None)
    return MedicationHistory(
        name=name, cells=[_cell(before, item) for before, item in zip(previous, found, strict=True)]
    )


def _cell(before: MedicationItem | None, item: MedicationItem | None) -> MedicationCell | None:
    if item is None:
        if before is None:
            return None
        return MedicationCell(dose=None, instructions=None, change="stopped")
    return MedicationCell(
        dose=item.dose, instructions=item.instructions, change=_change(before, item)
    )


def _change(before: MedicationItem | None, item: MedicationItem) -> MedicationChange | None:
    if before is None:
        return "started"
    change = compare_doses(before.dose, item.dose)
    if change is None and not same_text(before.instructions, item.instructions):
        return "instructions_changed"
    return change


def _since(key: str, visits: Sequence[MedicationVisit], lists: list[_Medications]) -> date:
    """Fecha de la primera de las visitas seguidas, hasta hoy, con la misma dosis."""
    dose = lists[-1][key].dose
    since = visits[-1].visit_date
    for visit, medications in zip(reversed(visits), reversed(lists), strict=True):
        item = medications.get(key)
        if item is None or compare_doses(item.dose, dose) is not None:
            break
        since = visit.visit_date
    return since


async def _items_of(
    db: AsyncSession, visit_ids: list[uuid.UUID]
) -> defaultdict[uuid.UUID, list[MedicationItem]]:
    items: defaultdict[uuid.UUID, list[MedicationItem]] = defaultdict(list)
    for item in await db.scalars(
        select(MedicationItem)
        .where(MedicationItem.visit_id.in_(visit_ids), MedicationItem.deleted_at.is_(None))
        .order_by(MedicationItem.position)
    ):
        items[item.visit_id].append(item)
    return items


def _check(data: VisitCreateRequest) -> None:
    if data.visit_date > datetime.now(UTC).date():
        raise AppError(status.HTTP_422_UNPROCESSABLE_CONTENT, "visit_date_in_future")
    names = [medication_key(medication.name) for medication in data.medications]
    if len(set(names)) != len(names):
        raise AppError(status.HTTP_422_UNPROCESSABLE_CONTENT, "duplicate_medication")


async def _save_items(
    db: AsyncSession, visit: MedicationVisit, medications: list[MedicationInput]
) -> None:
    """Actualiza, agrega y da de baja los medicamentos de la visita."""
    saved = {
        medication_key(item.name): item for item in (await _items_of(db, [visit.id]))[visit.id]
    }
    for position, medication in enumerate(medications, start=1):
        item = saved.pop(medication_key(medication.name), None)
        if item is None:
            item = MedicationItem(visit_id=visit.id)
            db.add(item)
        item.position = position
        item.name = medication.name
        item.dose = medication.dose
        item.instructions = medication.instructions
    for removed in saved.values():
        removed.deleted_at = datetime.now(UTC)
