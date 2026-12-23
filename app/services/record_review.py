"""Guardado de la revisión: lo que el usuario corrigió y confirmó pasa a ser el estudio."""

import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime

from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.lab_text import normalize_name
from app.models import BiomarkerAlias, LabResult, MedicalRecord, User
from app.schemas.records import RecordReviewRequest, ReviewedResult
from app.services.lab_review import Catalog, load_catalog
from app.services.records import get_record

_REVIEWABLE = ("needs_review", "confirmed", "failed")
_MAX_ALIAS_LENGTH = 100


async def save_review(
    db: AsyncSession, user: User, record_id: uuid.UUID, data: RecordReviewRequest
) -> MedicalRecord:
    """Guarda todo junto y confirma. Sirve igual para editar un estudio ya confirmado."""
    record = await get_record(db, user, record_id, lock=True)
    if record.status not in _REVIEWABLE:
        raise AppError(status.HTTP_409_CONFLICT, "invalid_record_status")
    if record.revision != data.revision:
        raise AppError(status.HTTP_409_CONFLICT, "record_changed")
    record.study_date = _checked_date(data.study_date)
    catalog = await load_catalog(db, user.id)
    _check_biomarkers(data.results, catalog)

    assigned = await _save_results(db, record, data.results)
    await _learn_names(db, user, catalog, assigned)

    record.laboratory = data.laboratory
    record.notes = data.notes
    record.status = "confirmed"
    record.confirmed_at = record.confirmed_at or datetime.now(UTC)
    record.revision += 1
    await db.commit()
    await db.refresh(record)
    return record


def _checked_date(value: date | None) -> date:
    if value is None:
        raise AppError(status.HTTP_422_UNPROCESSABLE_CONTENT, "study_date_required")
    if value > datetime.now(UTC).date():
        raise AppError(status.HTTP_422_UNPROCESSABLE_CONTENT, "study_date_in_future")
    return value


def _check_biomarkers(rows: list[ReviewedResult], catalog: Catalog) -> None:
    used = Counter(row.biomarker_id for row in rows if row.biomarker_id is not None)
    if any(biomarker_id not in catalog.entries for biomarker_id in used):
        raise AppError(status.HTTP_404_NOT_FOUND, "biomarker_not_found")
    if any(times > 1 for times in used.values()):
        raise AppError(status.HTTP_422_UNPROCESSABLE_CONTENT, "duplicate_biomarker")


async def _save_results(
    db: AsyncSession, record: MedicalRecord, rows: list[ReviewedResult]
) -> list[tuple[str, uuid.UUID]]:
    """Actualiza, agrega y da de baja filas.

    Devuelve los nombres impresos a los que el usuario les asignó otro análisis.
    """
    saved = {
        result.id: result
        for result in await db.scalars(
            select(LabResult).where(
                LabResult.record_id == record.id, LabResult.deleted_at.is_(None)
            )
        )
    }
    assigned = []
    for position, row in enumerate(rows, start=1):
        if row.id is None:
            result = LabResult(record_id=record.id, source="manual")
            db.add(result)
        else:
            found = saved.pop(row.id, None)
            if found is None:  # la fila ya no está, o no es de este estudio
                raise AppError(status.HTTP_409_CONFLICT, "record_changed")
            result = found
            if (
                result.source == "ai"
                and row.biomarker_id is not None
                and row.biomarker_id != result.biomarker_id
                and row.name_printed == result.name_printed
            ):
                assigned.append((row.name_printed, row.biomarker_id))
        for name, value in row.model_dump(exclude={"id"}).items():
            setattr(result, name, value)
        result.position = position
        result.issues = []  # el usuario ya lo miró
    for removed in saved.values():
        removed.deleted_at = datetime.now(UTC)
    return assigned


async def _learn_names(
    db: AsyncSession, user: User, catalog: Catalog, assigned: list[tuple[str, uuid.UUID]]
) -> None:
    """Recuerda, solo para esta persona, a qué análisis corresponde cada nombre impreso."""
    learned: defaultdict[str, set[uuid.UUID]] = defaultdict(set)
    for printed, biomarker_id in assigned:
        alias = normalize_name(printed)
        known = {entry.id for entry in catalog.find(alias)}
        if alias and len(alias) <= _MAX_ALIAS_LENGTH and biomarker_id not in known:
            learned[alias].add(biomarker_id)
    for alias, biomarker_ids in learned.items():
        # Si antes lo había asignado a otro análisis, vale la última corrección.
        await db.execute(
            delete(BiomarkerAlias).where(
                BiomarkerAlias.user_id == user.id, BiomarkerAlias.alias == alias
            )
        )
        await db.execute(
            insert(BiomarkerAlias)
            .values(
                [
                    {"biomarker_id": biomarker_id, "user_id": user.id, "alias": alias}
                    for biomarker_id in biomarker_ids
                ]
            )
            .on_conflict_do_nothing()
        )
