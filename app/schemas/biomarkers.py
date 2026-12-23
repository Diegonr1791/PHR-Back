import uuid
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from app.core.lab_text import normalize_name, normalize_unit
from app.schemas.text import no_null_character

Section = Literal["clinical_chemistry", "hematology", "hemostasis", "viral_markers", "immunology"]
MAX_NAME_LENGTH = 100
MAX_UNIT_LENGTH = 30


def _searchable_name(value: str) -> str:
    """El nombre también se guarda normalizado, para reconocerlo en los próximos informes."""
    if not 0 < len(normalize_name(value)) <= MAX_NAME_LENGTH:
        raise ValueError("name cannot be normalized")
    return value


def _searchable_unit(value: str) -> str:
    if len(normalize_unit(value)) > MAX_UNIT_LENGTH:
        raise ValueError("unit is too long")
    return value


class BiomarkerRow(BaseModel):
    """Un análisis del catálogo que ve el usuario."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    # Solo los del catálogo general tienen código.
    code: str | None
    name: str
    section: Section
    canonical_unit: str
    is_own: bool


class BiomarkerCreateRequest(BaseModel):
    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_LENGTH),
        AfterValidator(no_null_character),
        AfterValidator(_searchable_name),
    ]
    section: Section
    # Vacía si el análisis no tiene unidad.
    canonical_unit: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=MAX_UNIT_LENGTH),
        AfterValidator(no_null_character),
        AfterValidator(_searchable_unit),
    ]
