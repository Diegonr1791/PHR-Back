import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, PlainSerializer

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


# En la base son exactos; en la respuesta van como número, para los gráficos.
Number = Annotated[Decimal, PlainSerializer(float, return_type=float)]


class ResultRow(BaseModel):
    """Un valor del estudio: lo impreso y su versión en números."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    position: int
    biomarker_id: uuid.UUID | None
    name_printed: str
    value_printed: str
    unit_printed: str | None
    reference_printed: str | None
    value_numeric: Number | None
    ref_low: Number | None
    ref_high: Number | None
    # None si falta el número o la referencia: el valor se muestra sin clasificar.
    level: Literal["low", "normal", "high"] | None
    issues: list[str]
    source: Literal["ai", "manual"]


class RecordWarning(BaseModel):
    """`missing_row` (con el nombre del análisis) o `no_text`."""

    code: str
    name: str | None = None


class ExtractionStatus(BaseModel):
    """Estado de la lectura. `error_code` solo viene si el estudio está en `failed`."""

    status: RecordStatus
    error_code: str | None


class RecordDetail(BaseModel):
    id: uuid.UUID
    status: RecordStatus
    study_date: date | None
    laboratory: str | None
    notes: str | None
    revision: int
    created_at: datetime
    updated_at: datetime
    error_code: str | None
    files: list[RecordFile]
    results: list[ResultRow]
    warnings: list[RecordWarning]
