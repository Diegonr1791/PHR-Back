import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

RecordStatus = Literal["draft", "processing", "needs_review", "confirmed", "failed"]


class RecordFile(BaseModel):
    """Un archivo del estudio. No incluye su ruta en el almacenamiento."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    position: int
    original_name: str
    content_type: str
    size_bytes: int
    created_at: datetime


class RecordRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    study_date: date | None
    laboratory: str | None


class UploadedFile(RecordFile):
    # Otro estudio propio, o este mismo, que ya tiene el mismo archivo. Es solo un aviso.
    duplicate_of: RecordRef | None


class RecordDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: RecordStatus
    study_date: date | None
    laboratory: str | None
    notes: str | None
    revision: int
    created_at: datetime
    updated_at: datetime
    files: list[RecordFile]
