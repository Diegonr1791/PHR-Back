import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, Request, status
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, DbSession, ReaderDep, RunnerDep, SettingsDep, StorageDep
from app.core.csrf import require_csrf
from app.core.errors import AppError
from app.core.uploads import MAX_FILE_BYTES, clean_file_name
from app.schemas.records import (
    ExtractionStatus,
    RecordDetail,
    RecordFile,
    RecordRef,
    UploadedFile,
)
from app.services import extraction as extraction_service
from app.services import records as records_service

router = APIRouter(prefix="/records", tags=["records"], dependencies=[Depends(require_csrf)])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_record(user: CurrentUser, db: DbSession) -> RecordDetail:
    """Crea un estudio vacío, en `draft`, para subirle los archivos."""
    record = await records_service.create_record(db, user)
    return await records_service.record_detail(db, record)


@router.get("/{record_id}")
async def get_record(record_id: uuid.UUID, user: CurrentUser, db: DbSession) -> RecordDetail:
    record = await records_service.get_record(db, user, record_id)
    return await records_service.record_detail(db, record)


@router.post(
    "/{record_id}/files",
    status_code=status.HTTP_201_CREATED,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def upload_file(
    record_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    storage: StorageDep,
    x_file_name: Annotated[str | None, Header(max_length=2000)] = None,
    content_length: Annotated[int | None, Header()] = None,
) -> UploadedFile:
    """Sube un archivo. El cuerpo es el archivo mismo, sin formulario.

    Así la sesión y el tamaño se controlan antes de recibirlo. El nombre va en `X-File-Name`,
    codificado como URL, y no en la dirección, que queda en los registros del servidor.
    """
    if content_length is not None and content_length > MAX_FILE_BYTES:
        raise AppError(status.HTTP_413_CONTENT_TOO_LARGE, "file_too_large")
    attachment, duplicate = await records_service.add_file(
        db,
        storage,
        user,
        record_id,
        name=clean_file_name(x_file_name),
        stream=request.stream(),
    )
    return UploadedFile(
        **RecordFile.model_validate(attachment).model_dump(),
        duplicate_of=RecordRef.model_validate(duplicate) if duplicate else None,
    )


@router.post("/{record_id}/files/{file_id}/remove", status_code=status.HTTP_204_NO_CONTENT)
async def remove_file(
    record_id: uuid.UUID, file_id: uuid.UUID, user: CurrentUser, db: DbSession
) -> None:
    """Quita un archivo antes de la lectura. Es una baja lógica."""
    await records_service.remove_file(db, user, record_id, file_id)


@router.get("/{record_id}/files/{file_id}/content")
async def get_file_content(
    record_id: uuid.UUID,
    file_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    storage: StorageDep,
) -> StreamingResponse:
    """El archivo original, para verlo al lado de los valores o descargarlo."""
    record = await records_service.get_record(db, user, record_id)
    attachment = await records_service.get_file(db, record, file_id)
    return StreamingResponse(
        await storage.open(attachment.storage_key),
        media_type=attachment.content_type,
        headers={
            "Content-Length": str(attachment.size_bytes),
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(attachment.original_name)}",
            # La app lo muestra en un marco propio: es la única ruta que se puede enmarcar.
            "X-Frame-Options": "SAMEORIGIN",
            "Content-Security-Policy": "frame-ancestors 'self'",
        },
    )


@router.post("/{record_id}/extract", status_code=status.HTTP_202_ACCEPTED)
async def extract(
    record_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    settings: SettingsDep,
    storage: StorageDep,
    reader: ReaderDep,
    runner: RunnerDep,
) -> ExtractionStatus:
    """Pide la lectura con IA, o la reintenta si falló. Sigue en segundo plano."""
    run = await extraction_service.request_extraction(db, user, record_id, reader, settings)
    if reader is not None:
        runner.start(run.id, storage, reader)
    return ExtractionStatus(status="processing", error_code=None)


@router.get("/{record_id}/status")
async def get_status(
    record_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    storage: StorageDep,
    reader: ReaderDep,
    runner: RunnerDep,
) -> ExtractionStatus:
    """Estado liviano, para consultarlo cada pocos segundos durante la lectura.

    Si la lectura se cortó por un reinicio del servidor, la vuelve a poner en marcha.
    """
    record = await records_service.get_record(db, user, record_id)
    interrupted = await extraction_service.find_interrupted(db, record, runner.is_active)
    if interrupted is not None and reader is not None:
        runner.start(interrupted, storage, reader)
    run = await records_service.latest_run(db, record)
    return ExtractionStatus.model_validate(
        {"status": record.status, "error_code": records_service.error_code(record, run)}
    )
