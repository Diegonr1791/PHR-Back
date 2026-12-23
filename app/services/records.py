"""Estudios de laboratorio y sus archivos. Toda consulta filtra por el dueño del estudio."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from tempfile import SpooledTemporaryFile
from typing import IO, Any, cast

from fastapi import status
from sqlalchemy import ColumnElement, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.storage import Storage
from app.core.uploads import InspectedFile, inspect, receive
from app.models import ExtractionRun, LabResult, MedicalRecord, RecordAttachment, User
from app.schemas.records import (
    RecordDetail,
    RecordFile,
    RecordRef,
    RecordRow,
    RecordSort,
    RecordStatus,
    RecordWarning,
    ResultRow,
    SortOrder,
)

MAX_FILES = 10
# Hasta este tamaño el archivo queda en memoria; después pasa a un temporal en disco.
_SPOOL_BYTES = 1024 * 1024
# Orden de la columna Estado: los pasos que recorre un estudio.
_STATUS_ORDER: dict[RecordStatus, int] = {
    "draft": 1,
    "processing": 2,
    "failed": 3,
    "needs_review": 4,
    "confirmed": 5,
}


async def create_record(db: AsyncSession, user: User) -> MedicalRecord:
    record = MedicalRecord(user_id=user.id)
    db.add(record)
    await db.commit()
    await db.refresh(record)
    return record


async def list_records(
    db: AsyncSession,
    user: User,
    *,
    deleted: bool,
    page: int,
    page_size: int,
    sort: RecordSort = "study_date",
    order: SortOrder = "desc",
) -> tuple[list[RecordRow], int]:
    """Una página de estudios. A igual valor en la columna elegida, del más nuevo al más viejo."""
    mine = (
        MedicalRecord.user_id == user.id,
        MedicalRecord.deleted_at.is_not(None) if deleted else MedicalRecord.deleted_at.is_(None),
    )
    total = await db.scalar(select(func.count()).select_from(MedicalRecord).where(*mine))
    out_of_range = (
        select(func.count())
        .select_from(LabResult)
        .where(
            LabResult.record_id == MedicalRecord.id,
            LabResult.deleted_at.is_(None),
            or_(
                LabResult.value_numeric < LabResult.ref_low,
                LabResult.value_numeric > LabResult.ref_high,
            ),
        )
        .scalar_subquery()
    )
    # Sin tildes: el mismo laboratorio puede venir escrito de las dos formas.
    laboratory = func.translate(
        func.lower(MedicalRecord.laboratory), "áéíóúüñÁÉÍÓÚÜÑ", "aeiouun" * 2
    )
    columns: dict[RecordSort, ColumnElement[Any]] = {
        "study_date": MedicalRecord.study_date.expression,
        "laboratory": laboratory,
        "out_of_range_count": case((MedicalRecord.status == "confirmed", out_of_range)),
        "created_at": MedicalRecord.created_at.expression,
        "status": case(_STATUS_ORDER, value=MedicalRecord.status),
        "deleted_at": MedicalRecord.deleted_at.expression,
    }
    column = columns[sort].asc() if order == "asc" else columns[sort].desc()
    # Lo que no tiene dato va al final, salvo los estudios sin fecha: son los que falta completar.
    undated_first = sort == "study_date" and order == "desc"
    rows = await db.execute(
        select(MedicalRecord, out_of_range)
        .where(*mine)
        .order_by(
            column.nulls_first() if undated_first else column.nulls_last(),
            MedicalRecord.study_date.desc().nulls_first(),
            MedicalRecord.created_at.desc(),
            MedicalRecord.id,
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = [
        RecordRow(
            id=record.id,
            status=cast(RecordStatus, record.status),
            study_date=record.study_date,
            laboratory=record.laboratory,
            out_of_range_count=count if record.status == "confirmed" else None,
            created_at=record.created_at,
            deleted_at=record.deleted_at,
        )
        for record, count in rows
    ]
    return items, total or 0


async def get_record(
    db: AsyncSession,
    user: User,
    record_id: uuid.UUID,
    *,
    lock: bool = False,
    include_deleted: bool = False,
) -> MedicalRecord:
    """Un estudio propio. El de otra persona, o uno eliminado, responde como inexistente."""
    query = select(MedicalRecord).where(
        MedicalRecord.id == record_id, MedicalRecord.user_id == user.id
    )
    if not include_deleted:
        query = query.where(MedicalRecord.deleted_at.is_(None))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    record = await db.scalar(query)
    if record is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "record_not_found")
    return record


async def record_detail(db: AsyncSession, record: MedicalRecord) -> RecordDetail:
    files = await db.scalars(
        select(RecordAttachment)
        .where(RecordAttachment.record_id == record.id, RecordAttachment.deleted_at.is_(None))
        .order_by(RecordAttachment.position)
    )
    results = await db.scalars(
        select(LabResult)
        .where(LabResult.record_id == record.id, LabResult.deleted_at.is_(None))
        .order_by(LabResult.position)
    )
    run = await latest_run(db, record)
    warnings = run.warnings if run is not None and record.status == "needs_review" else []
    similar = await _find_similar(db, record)
    return RecordDetail(
        id=record.id,
        status=cast(RecordStatus, record.status),
        study_date=record.study_date,
        laboratory=record.laboratory,
        notes=record.notes,
        revision=record.revision,
        created_at=record.created_at,
        updated_at=record.updated_at,
        error_code=error_code(record, run),
        files=[RecordFile.model_validate(file) for file in files],
        results=[ResultRow.model_validate(result) for result in results],
        warnings=[RecordWarning.model_validate(item) for item in warnings],
        similar_record=RecordRef.model_validate(similar) if similar else None,
    )


async def _find_similar(db: AsyncSession, record: MedicalRecord) -> MedicalRecord | None:
    """El estudio propio más viejo con la misma fecha y laboratorio."""
    if record.study_date is None or record.laboratory is None:
        return None
    similar: MedicalRecord | None = await db.scalar(
        select(MedicalRecord)
        .where(
            MedicalRecord.user_id == record.user_id,
            MedicalRecord.id != record.id,
            MedicalRecord.deleted_at.is_(None),
            MedicalRecord.study_date == record.study_date,
            func.lower(MedicalRecord.laboratory) == func.lower(record.laboratory),
        )
        .order_by(MedicalRecord.created_at)
        .limit(1)
    )
    return similar


async def archive_record(db: AsyncSession, user: User, record_id: uuid.UUID) -> None:
    """Baja lógica: sale de la lista y de los gráficos, y se puede recuperar."""
    record = await get_record(db, user, record_id, lock=True)
    if record.status == "processing":
        raise AppError(status.HTTP_409_CONFLICT, "invalid_record_status")
    record.deleted_at = datetime.now(UTC)
    await db.commit()


async def restore_record(db: AsyncSession, user: User, record_id: uuid.UUID) -> MedicalRecord:
    """Recupera un estudio eliminado, en el estado en que estaba."""
    record = await get_record(db, user, record_id, lock=True, include_deleted=True)
    if record.deleted_at is None:
        raise AppError(status.HTTP_409_CONFLICT, "invalid_record_status")
    record.deleted_at = None
    await db.commit()
    await db.refresh(record)
    return record


async def latest_run(db: AsyncSession, record: MedicalRecord) -> ExtractionRun | None:
    """La última lectura del estudio, con su estado actual en la base."""
    run: ExtractionRun | None = await db.scalar(
        select(ExtractionRun)
        .where(ExtractionRun.record_id == record.id)
        .order_by(ExtractionRun.created_at.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return run


def error_code(record: MedicalRecord, run: ExtractionRun | None) -> str | None:
    return run.error_code if run is not None and record.status == "failed" else None


async def _check_can_add_file(db: AsyncSession, record: MedicalRecord) -> None:
    _check_draft(record)
    count = await db.scalar(
        select(func.count())
        .select_from(RecordAttachment)
        .where(RecordAttachment.record_id == record.id, RecordAttachment.deleted_at.is_(None))
    )
    if (count or 0) >= MAX_FILES:
        raise AppError(status.HTTP_409_CONFLICT, "too_many_files")


def _check_draft(record: MedicalRecord) -> None:
    if record.status != "draft":
        raise AppError(status.HTTP_409_CONFLICT, "invalid_record_status")


async def _find_duplicate(db: AsyncSession, user: User, sha256: str) -> MedicalRecord | None:
    """El estudio propio más viejo que ya tiene el mismo archivo."""
    duplicate: MedicalRecord | None = await db.scalar(
        select(MedicalRecord)
        .join(RecordAttachment, RecordAttachment.record_id == MedicalRecord.id)
        .where(
            MedicalRecord.user_id == user.id,
            MedicalRecord.deleted_at.is_(None),
            RecordAttachment.sha256 == sha256,
            RecordAttachment.deleted_at.is_(None),
        )
        .order_by(MedicalRecord.created_at)
        .limit(1)
    )
    return duplicate


async def add_file(
    db: AsyncSession,
    storage: Storage,
    user: User,
    record_id: uuid.UUID,
    *,
    name: str,
    stream: AsyncIterator[bytes],
) -> tuple[RecordAttachment, MedicalRecord | None]:
    """Recibe, controla y guarda un archivo. Devuelve también el estudio que ya lo tenía."""
    await _check_can_add_file(db, await get_record(db, user, record_id))
    # Libera la conexión: la subida puede tardar y no la necesita.
    await db.commit()

    with SpooledTemporaryFile(max_size=_SPOOL_BYTES) as temporary:
        file = cast(IO[bytes], temporary)
        await receive(stream, file)
        inspected = await asyncio.to_thread(inspect, file)

        # Se vuelve a controlar con el estudio bloqueado, por si llegaron dos archivos a la vez.
        record = await get_record(db, user, record_id, lock=True)
        await _check_can_add_file(db, record)
        duplicate = await _find_duplicate(db, user, inspected.sha256)
        attachment = await _new_attachment(db, record, name, inspected)
        await storage.put(attachment.storage_key, file, inspected.content_type)
        await db.commit()

    await db.refresh(attachment)
    return attachment, duplicate


async def _new_attachment(
    db: AsyncSession, record: MedicalRecord, name: str, inspected: InspectedFile
) -> RecordAttachment:
    last_position = await db.scalar(
        select(func.max(RecordAttachment.position)).where(RecordAttachment.record_id == record.id)
    )
    attachment_id = uuid.uuid4()
    attachment = RecordAttachment(
        id=attachment_id,
        record_id=record.id,
        position=(last_position or 0) + 1,
        storage_key=f"{record.user_id}/{record.id}/{attachment_id}",
        original_name=name,
        content_type=inspected.content_type,
        size_bytes=inspected.size_bytes,
        sha256=inspected.sha256,
        text_content=inspected.text_content,
    )
    db.add(attachment)
    return attachment


async def get_file(db: AsyncSession, record: MedicalRecord, file_id: uuid.UUID) -> RecordAttachment:
    attachment = await db.scalar(
        select(RecordAttachment).where(
            RecordAttachment.id == file_id,
            RecordAttachment.record_id == record.id,
            RecordAttachment.deleted_at.is_(None),
        )
    )
    if attachment is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "file_not_found")
    return attachment


async def remove_file(
    db: AsyncSession, user: User, record_id: uuid.UUID, file_id: uuid.UUID
) -> None:
    """Baja lógica: el archivo deja de verse, pero sigue en el almacenamiento."""
    record = await get_record(db, user, record_id, lock=True)
    attachment = await get_file(db, record, file_id)
    _check_draft(record)
    attachment.deleted_at = datetime.now(UTC)
    await db.commit()
