import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

from app.schemas.text import empty_to_none, no_null_character

RecordStatus = Literal["draft", "processing", "needs_review", "confirmed", "failed"]
RecordSort = Literal[
    "study_date", "laboratory", "out_of_range_count", "created_at", "status", "deleted_at"
]
SortOrder = Literal["asc", "desc"]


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


Level = Literal["low", "normal", "high"]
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
    level: Level | None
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
    # Solo mientras está a revisar: después de confirmar ya no aplican.
    warnings: list[RecordWarning]
    # Otro estudio propio con la misma fecha y laboratorio. Es solo un aviso.
    similar_record: RecordRef | None


class RecordRow(RecordRef):
    """Una fila de la lista de estudios."""

    status: RecordStatus
    # Valores fuera de referencia. None si todavía no se confirmaron los valores.
    out_of_range_count: int | None
    created_at: datetime
    deleted_at: datetime | None


class RecordPage(BaseModel):
    items: list[RecordRow]
    total: int
    page: int
    page_size: int


def _required_text(length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=length)


def _optional_text(length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, max_length=length)


Printed = Annotated[str, _required_text(255), AfterValidator(no_null_character)]
_Text = AfterValidator(no_null_character)
_Empty = AfterValidator(empty_to_none)
ExactNumber = Annotated[Decimal, Field(max_digits=20, decimal_places=10, allow_inf_nan=False)]


class ReviewedResult(BaseModel):
    """Un valor tal como lo dejó el usuario.

    Los números van aparte del texto: son los que la pantalla mostró y el usuario confirmó, así
    "6.500" no se vuelve a interpretar al guardar.
    """

    # Sin `id` es una fila que agregó el usuario.
    id: uuid.UUID | None = None
    # None si el análisis no está en el catálogo: se guarda igual, pero no se grafica.
    biomarker_id: uuid.UUID | None = None
    name_printed: Printed
    value_printed: Printed
    unit_printed: Annotated[Annotated[str, _optional_text(50), _Text] | None, _Empty] = None
    reference_printed: Annotated[Annotated[str, _optional_text(1000), _Text] | None, _Empty] = None
    # None si el resultado no es un número ("< 0,5", "Negativo").
    value_numeric: ExactNumber | None = None
    ref_low: ExactNumber | None = None
    ref_high: ExactNumber | None = None

    @model_validator(mode="after")
    def reference_ordered(self) -> "ReviewedResult":
        if self.ref_low is not None and self.ref_high is not None and self.ref_low > self.ref_high:
            raise ValueError("ref_low is greater than ref_high")
        return self


class RecordReviewRequest(BaseModel):
    """La revisión completa. Una fila guardada que no viene en `results` se da de baja."""

    # La que devolvió el detalle: si cambió, otra pestaña guardó antes.
    revision: int
    study_date: date | None
    laboratory: Annotated[Annotated[str, _optional_text(255), _Text] | None, _Empty] = None
    notes: Annotated[Annotated[str, _optional_text(5000), _Text] | None, _Empty] = None
    results: Annotated[list[ReviewedResult], Field(min_length=1, max_length=300)]
