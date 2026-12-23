import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.text import empty_to_none, no_null_character

# Qué pasó con un medicamento en una visita, comparada con la anterior.
MedicationChange = Literal[
    "started", "increased", "decreased", "changed", "instructions_changed", "stopped"
]


def _required(length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=length)


def _optional(length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, max_length=length)


_Text = AfterValidator(no_null_character)
_Empty = AfterValidator(empty_to_none)


class MedicationInput(BaseModel):
    name: Annotated[str, _required(255), _Text]
    # Texto libre: "50 mg", "media pastilla".
    dose: Annotated[str, _required(100), _Text]
    instructions: Annotated[Annotated[str, _optional(500), _Text] | None, _Empty] = None


class VisitCreateRequest(BaseModel):
    """La visita con todo lo que se toma desde ese día, no solo lo que cambió."""

    visit_date: date
    doctor: Annotated[Annotated[str, _optional(255), _Text] | None, _Empty] = None
    notes: Annotated[Annotated[str, _optional(5000), _Text] | None, _Empty] = None
    # Puede ir vacía: el médico suspendió todo.
    medications: Annotated[list[MedicationInput], Field(max_length=100)]


class VisitUpdateRequest(VisitCreateRequest):
    # La que devolvió el detalle: si cambió, otra pestaña guardó antes.
    revision: int


class MedicationRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    dose: str
    instructions: str | None


class VisitRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    visit_date: date
    doctor: str | None


class VisitDetail(VisitRef):
    notes: str | None
    revision: int
    created_at: datetime
    updated_at: datetime
    medications: list[MedicationRow]


class VisitRow(VisitRef):
    """Una fila de la lista de visitas."""

    medication_count: int
    created_at: datetime
    deleted_at: datetime | None


class VisitPage(BaseModel):
    items: list[VisitRow]
    total: int
    page: int
    page_size: int


class CurrentMedication(MedicationRow):
    # Fecha de la visita desde la que se toma esta misma dosis.
    since: date


class MedicationCell(BaseModel):
    """Un medicamento en una visita. Sin dosis si esa visita lo suspendió."""

    dose: str | None
    instructions: str | None
    # None si sigue igual que en la visita anterior.
    change: MedicationChange | None


class MedicationHistory(BaseModel):
    name: str
    # Una por visita, en el orden de `visits`. None si en esa visita no se tomaba.
    cells: list[MedicationCell | None]


class MedicationOverview(BaseModel):
    """La medicación actual, que es la de la visita más nueva, y cómo cambió en cada una."""

    current: list[CurrentMedication]
    # De la más vieja a la más nueva.
    visits: list[VisitRef]
    # Primero lo que se toma hoy; después lo suspendido, de lo más reciente a lo más viejo.
    history: list[MedicationHistory]
