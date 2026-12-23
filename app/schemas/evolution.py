"""Datos de los gráficos. Todo sale de estudios confirmados y se calcula con código."""

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.schemas.biomarkers import Section
from app.schemas.records import Level, Number, RecordRef


class EvolutionPoint(BaseModel):
    """Un valor en la unidad del gráfico, con la referencia de su propio estudio."""

    record_id: uuid.UUID
    study_date: date
    value: Number
    ref_low: Number | None
    ref_high: Number | None
    level: Level | None
    # Respecto del valor anterior, aunque haya quedado fuera del período elegido.
    change: Number | None
    # None también si el valor anterior es cero.
    change_percent: Number | None
    # Lo impreso, que puede estar en otra unidad.
    value_printed: str
    unit_printed: str | None


class HiddenValue(BaseModel):
    """Un valor confirmado que no se puede ubicar en el gráfico."""

    record_id: uuid.UUID
    study_date: date
    value_printed: str
    unit_printed: str | None
    # `not_numeric`: "< 0,5" o "Negativo". `unknown_unit`: no se sabe cómo convertirla.
    reason: Literal["not_numeric", "unknown_unit"]


class EvolutionSeries(BaseModel):
    biomarker_id: uuid.UUID
    code: str | None
    name: str
    unit: str
    points: list[EvolutionPoint]
    hidden: list[HiddenValue]


class SectionSummary(BaseModel):
    """Para el selector: cuántos análisis tienen su último valor fuera de referencia."""

    section: Section
    biomarkers_count: int
    out_of_range_count: int


class Evolution(BaseModel):
    section: Section
    sections: list[SectionSummary]
    # Los estudios que aparecen en `series`, del más viejo al más nuevo: son las columnas.
    records: list[RecordRef]
    series: list[EvolutionSeries]
