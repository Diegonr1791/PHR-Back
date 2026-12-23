"""Lectura de un estudio con IA: pedido, ejecución en segundo plano y recuperación.

El estado vive en la base (`extraction_runs`), no en memoria: si el servidor se reinicia a mitad
de una lectura, la siguiente consulta del estado la retoma.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

from fastapi import status
from sqlalchemy import CursorResult, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppError
from app.core.reader import PROMPT_VERSION, Reader, ReaderError, Reading, RemoteFile
from app.core.storage import Storage
from app.models import ExtractionRun, LabResult, MedicalRecord, RecordAttachment, User
from app.services.lab_review import load_catalog, review_report
from app.services.records import get_record, latest_run

logger = logging.getLogger(__name__)

SessionFactory = async_sessionmaker[AsyncSession]

# Una lectura en curso renueva su vencimiento antes de cada espera; si venció, se cortó.
LEASE = timedelta(minutes=4)
# La primera ejecución más una, si se cortó por un reinicio.
MAX_ATTEMPTS = 2
# Pausas entre reintentos cuando Gemini está saturado (pasa seguido en el plan gratuito).
RETRY_DELAYS = (5, 10, 20, 40, 60, 60, 60, 60)
MAX_READING_SECONDS = 10 * 60


def _now() -> datetime:
    return datetime.now(UTC)


# --- Pedido y estado --------------------------------------------------------------


async def request_extraction(
    db: AsyncSession, user: User, record_id: uuid.UUID, reader: Reader | None, settings: Settings
) -> ExtractionRun:
    """Deja la lectura en cola y el estudio en `processing`. Quien llama la pone en marcha."""
    # Bloquea al usuario para que dos pedidos a la vez no superen juntos el límite diario.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    record = await get_record(db, user, record_id, lock=True)
    if record.status not in ("draft", "failed"):
        raise AppError(status.HTTP_409_CONFLICT, "invalid_record_status")
    files = await db.scalar(
        select(func.count())
        .select_from(RecordAttachment)
        .where(RecordAttachment.record_id == record.id, RecordAttachment.deleted_at.is_(None))
    )
    if not files:
        raise AppError(status.HTTP_409_CONFLICT, "no_files")
    if reader is None:
        raise AppError(status.HTTP_503_SERVICE_UNAVAILABLE, "ai_unavailable")
    recent = await db.scalar(
        select(func.count())
        .select_from(ExtractionRun)
        .join(MedicalRecord, MedicalRecord.id == ExtractionRun.record_id)
        .where(
            MedicalRecord.user_id == user.id,
            ExtractionRun.created_at > _now() - timedelta(days=1),
        )
    )
    if (recent or 0) >= settings.ai_daily_limit:
        raise AppError(status.HTTP_429_TOO_MANY_REQUESTS, "ai_daily_limit")

    run = ExtractionRun(record_id=record.id, model=reader.model, prompt_version=PROMPT_VERSION)
    db.add(run)
    record.status = "processing"
    # Una pestaña abierta antes de la lectura no puede pisar lo que se lea.
    record.revision += 1
    await db.commit()
    return run


async def find_interrupted(
    db: AsyncSession, record: MedicalRecord, is_active: Callable[[uuid.UUID], bool]
) -> uuid.UUID | None:
    """La lectura del estudio, si quedó cortada y hay que volver a ponerla en marcha."""
    if record.status != "processing":
        return None
    run = await latest_run(db, record)
    if run is None or is_active(run.id):
        return None
    if run.status == "queued":
        return run.id
    expired = run.lease_expires_at is None or run.lease_expires_at < _now()
    return run.id if run.status == "running" and expired else None


# --- Ejecución --------------------------------------------------------------------


class _LostRunError(Exception):
    """Otra ejecución tomó esta lectura: esta termina sin tocar nada."""


class _Execution:
    """Una ejecución de una lectura. `attempt` evita que dos ejecuciones se pisen."""

    def __init__(
        self, sessions: SessionFactory, storage: Storage, reader: Reader, run_id: uuid.UUID
    ) -> None:
        self.sessions = sessions
        self.storage = storage
        self.reader = reader
        self.run_id = run_id
        self.attempt = 0

    async def _update_run(self, db: AsyncSession, **values: Any) -> None:
        result = cast(
            CursorResult[Any],
            await db.execute(
                update(ExtractionRun)
                .where(
                    ExtractionRun.id == self.run_id,
                    ExtractionRun.status == "running",
                    ExtractionRun.attempts == self.attempt,
                )
                .values(**values)
            ),
        )
        if result.rowcount != 1:
            raise _LostRunError

    async def claim(self) -> bool:
        """Toma la lectura si está en cola o si la ejecución anterior se cortó."""
        now = _now()
        async with self.sessions() as db:
            attempt = await db.scalar(
                update(ExtractionRun)
                .where(
                    ExtractionRun.id == self.run_id,
                    or_(
                        ExtractionRun.status == "queued",
                        (ExtractionRun.status == "running")
                        & (ExtractionRun.lease_expires_at < now),
                    ),
                )
                .values(
                    status="running",
                    attempts=ExtractionRun.attempts + 1,
                    started_at=func.coalesce(ExtractionRun.started_at, now),
                    lease_expires_at=now + LEASE,
                )
                .returning(ExtractionRun.attempts)
            )
            await db.commit()
        self.attempt = attempt or 0
        return attempt is not None

    async def _renew_lease(self) -> None:
        async with self.sessions() as db:
            await self._update_run(db, lease_expires_at=_now() + LEASE)
            await db.commit()

    async def _retrying[T](self, operation: Callable[[], Awaitable[T]], deadline: float) -> T:
        """Repite la operación con pausas crecientes mientras el error sea pasajero."""
        for delay in (*RETRY_DELAYS, None):
            await self._renew_lease()
            try:
                return await operation()
            except ReaderError as exc:
                out_of_time = delay is None or asyncio.get_running_loop().time() + delay > deadline
                if not exc.retryable or out_of_time:
                    raise
                await asyncio.sleep(delay or 0)
        raise AssertionError("unreachable")

    async def _files(self) -> list[RecordAttachment]:
        async with self.sessions() as db:
            files = await db.scalars(
                select(RecordAttachment)
                .join(ExtractionRun, ExtractionRun.record_id == RecordAttachment.record_id)
                .where(ExtractionRun.id == self.run_id, RecordAttachment.deleted_at.is_(None))
                .order_by(RecordAttachment.position)
            )
            return list(files)

    async def _upload(self, file: RecordAttachment) -> RemoteFile:
        return await self.reader.upload(
            await self.storage.open(file.storage_key),
            content_type=file.content_type,
            size=file.size_bytes,
        )

    async def read(self, files: list[RecordAttachment]) -> Reading:
        deadline = asyncio.get_running_loop().time() + MAX_READING_SECONDS
        uploaded: list[RemoteFile] = []
        try:
            for file in files:
                uploaded.append(
                    await self._retrying(lambda file=file: self._upload(file), deadline)  # type: ignore[misc]
                )
            return await self._retrying(lambda: self.reader.read(uploaded), deadline)
        finally:
            for remote in uploaded:
                try:
                    await self.reader.delete(remote)
                except ReaderError:
                    # Igual vence solo a las 48 horas.
                    logger.warning("could not delete remote file of run %s", self.run_id)

    async def save(self, reading: Reading, files: list[RecordAttachment]) -> None:
        """Guarda los valores para revisar. Todo o nada, junto con el cambio de estado."""
        async with self.sessions() as db:
            record = await self._locked_record(db)
            catalog = await load_catalog(db, record.user_id)
            review = review_report(reading.report, [file.text_content for file in files], catalog)
            await self._update_run(
                db,
                status="succeeded",
                raw_response=reading.report.model_dump(mode="json"),
                warnings=review.warnings,
                input_tokens=reading.input_tokens,
                output_tokens=reading.output_tokens,
                finished_at=_now(),
            )
            record.status = "needs_review"
            record.study_date = _valid_study_date(reading.report.study_date)
            record.laboratory = _clip(reading.report.institution, 255)
            db.add_all(
                LabResult(
                    record_id=record.id,
                    biomarker_id=row.biomarker_id,
                    position=position,
                    name_printed=_clip(row.name_printed, 255) or "",
                    value_printed=_clip(row.value_printed, 255) or "",
                    unit_printed=_clip(row.unit_printed, 50),
                    reference_printed=_clip(row.reference_printed, 1000),
                    value_numeric=row.value_numeric,
                    ref_low=row.ref_low,
                    ref_high=row.ref_high,
                    issues=row.issues,
                    source="ai",
                )
                for position, row in enumerate(review.rows, start=1)
            )
            await db.commit()

    async def fail(self, code: str, report: dict[str, Any] | None = None) -> None:
        async with self.sessions() as db:
            record = await self._locked_record(db)
            await self._update_run(
                db, status="failed", error_code=code, raw_response=report, finished_at=_now()
            )
            record.status = "failed"
            await db.commit()

    async def _locked_record(self, db: AsyncSession) -> MedicalRecord:
        record: MedicalRecord | None = await db.scalar(
            select(MedicalRecord)
            .join(ExtractionRun, ExtractionRun.record_id == MedicalRecord.id)
            .where(ExtractionRun.id == self.run_id)
            .with_for_update(of=MedicalRecord)
        )
        if record is None:
            raise _LostRunError
        return record


def _clip(value: str | None, length: int) -> str | None:
    """Recorta a lo que entra en la columna."""
    return value.strip()[:length] or None if value else None


def _valid_study_date(value: date | None) -> date | None:
    """Una fecha futura es un error de lectura: queda vacía y la pone el usuario."""
    return value if value is not None and value <= _now().date() else None


async def run_extraction(
    sessions: SessionFactory, storage: Storage, reader: Reader, run_id: uuid.UUID
) -> None:
    """Ejecuta una lectura de principio a fin. Nunca lanza: todo error queda en la base."""
    execution = _Execution(sessions, storage, reader, run_id)
    try:
        if not await execution.claim():
            return
        if execution.attempt > MAX_ATTEMPTS:
            await execution.fail("interrupted")
            return
        files = await execution._files()
        try:
            reading = await execution.read(files)
        except ReaderError as exc:
            await execution.fail(exc.code)
            return
        except AppError as exc:  # el almacenamiento no responde
            await execution.fail(exc.code)
            return
        if not reading.report.rows:
            await execution.fail("not_a_lab_report", reading.report.model_dump(mode="json"))
            return
        await execution.save(reading, files)
    except _LostRunError:
        logger.info("run %s was taken over", run_id)
    except Exception as exc:
        # Sin el mensaje ni el detalle: un error de la base puede repetir valores del estudio.
        logger.error("run %s crashed: %s", run_id, type(exc).__name__)
        try:
            await execution.fail("internal_error")
        except Exception as second:
            logger.error("run %s could not be closed: %s", run_id, type(second).__name__)


class ExtractionRunner:
    """Corre las lecturas en segundo plano, de a una, dentro del mismo proceso.

    Alcanza para una sola instancia chica. De a una, porque el servidor gratuito tiene poca
    memoria y Gemini limita los pedidos por minuto.
    """

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._one_at_a_time = asyncio.Semaphore(1)

    def is_active(self, run_id: uuid.UUID) -> bool:
        return run_id in self._tasks

    def start(self, run_id: uuid.UUID, storage: Storage, reader: Reader) -> None:
        if self.is_active(run_id):
            return
        # El diccionario guarda la referencia: sin ella, Python podría descartar la tarea.
        task = asyncio.create_task(self._run(run_id, storage, reader))
        self._tasks[run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run_id, None))

    async def _run(self, run_id: uuid.UUID, storage: Storage, reader: Reader) -> None:
        async with self._one_at_a_time:
            await run_extraction(self._sessions, storage, reader, run_id)
