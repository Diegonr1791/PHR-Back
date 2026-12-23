"""Series para los gráficos de evolución: solo valores de estudios confirmados."""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import cast

from sqlalchemy import Row, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.lab_text import result_unit
from app.models import Biomarker, BiomarkerUnit, LabResult, MedicalRecord, User
from app.models.biomarker import BIOMARKER_SECTIONS
from app.schemas.biomarkers import Section
from app.schemas.evolution import (
    Evolution,
    EvolutionPoint,
    EvolutionSeries,
    HiddenValue,
    SectionSummary,
)
from app.schemas.records import Level, RecordRef
from app.services.biomarkers import list_biomarkers


@dataclass(frozen=True)
class _Value:
    result: LabResult
    record: MedicalRecord
    study_date: date


async def get_evolution(
    db: AsyncSession, user: User, section: Section, from_date: date | None
) -> Evolution:
    values: defaultdict[uuid.UUID, list[_Value]] = defaultdict(list)
    for result, record in await _confirmed_results(db, user):
        if result.biomarker_id is not None and record.study_date is not None:
            values[result.biomarker_id].append(_Value(result, record, record.study_date))
    factors: defaultdict[uuid.UUID, dict[str, Decimal]] = defaultdict(dict)
    for unit in await db.scalars(
        select(BiomarkerUnit).where(BiomarkerUnit.biomarker_id.in_(values))
    ):
        factors[unit.biomarker_id][unit.unit] = unit.factor

    series: defaultdict[str, list[EvolutionSeries]] = defaultdict(list)
    for biomarker in await list_biomarkers(db, user):
        one = _series(biomarker, values[biomarker.id], factors[biomarker.id], from_date)
        if one.points or one.hidden:
            series[biomarker.section].append(one)

    chosen = series[section]
    shown = {point.record_id for one in chosen for point in one.points}
    shown |= {value.record_id for one in chosen for value in one.hidden}
    records = {value.record.id: value.record for group in values.values() for value in group}
    return Evolution(
        section=section,
        sections=[_summary(name, series[name]) for name in BIOMARKER_SECTIONS],
        records=[
            RecordRef.model_validate(record)
            for record in sorted(records.values(), key=_chronological)
            if record.id in shown
        ],
        series=chosen,
    )


def _chronological(record: MedicalRecord) -> tuple[date, float, str]:
    return record.study_date or date.min, record.created_at.timestamp(), str(record.id)


async def _confirmed_results(
    db: AsyncSession, user: User
) -> Sequence[Row[LabResult, MedicalRecord]]:
    """Del más viejo al más nuevo."""
    rows = await db.execute(
        select(LabResult, MedicalRecord)
        .join(MedicalRecord, MedicalRecord.id == LabResult.record_id)
        .where(
            MedicalRecord.user_id == user.id,
            MedicalRecord.status == "confirmed",
            MedicalRecord.deleted_at.is_(None),
            LabResult.deleted_at.is_(None),
            LabResult.biomarker_id.is_not(None),
        )
        .order_by(MedicalRecord.study_date, MedicalRecord.created_at, MedicalRecord.id)
    )
    return rows.all()


def _series(
    biomarker: Biomarker,
    values: list[_Value],
    factors: dict[str, Decimal],
    from_date: date | None,
) -> EvolutionSeries:
    points: list[EvolutionPoint] = []
    hidden: list[HiddenValue] = []
    previous: Decimal | None = None
    for value in values:
        result = value.result
        in_period = from_date is None or value.study_date >= from_date
        factor = factors.get(
            result_unit(result.name_printed, result.value_printed, result.unit_printed)
        )
        if result.value_numeric is None or factor is None:
            if in_period:
                hidden.append(
                    HiddenValue(
                        record_id=value.record.id,
                        study_date=value.study_date,
                        value_printed=result.value_printed,
                        unit_printed=result.unit_printed,
                        reason="not_numeric" if result.value_numeric is None else "unknown_unit",
                    )
                )
            continue
        number = result.value_numeric * factor
        if in_period:
            points.append(
                EvolutionPoint(
                    record_id=value.record.id,
                    study_date=value.study_date,
                    value=number,
                    ref_low=None if result.ref_low is None else result.ref_low * factor,
                    ref_high=None if result.ref_high is None else result.ref_high * factor,
                    level=cast(Level | None, result.level),
                    change=None if previous is None else number - previous,
                    change_percent=_percent(number, previous),
                    value_printed=result.value_printed,
                    unit_printed=result.unit_printed,
                )
            )
        previous = number
    return EvolutionSeries(
        biomarker_id=biomarker.id,
        code=biomarker.code,
        name=biomarker.name,
        unit=biomarker.canonical_unit,
        points=points,
        hidden=hidden,
    )


def _percent(number: Decimal, previous: Decimal | None) -> Decimal | None:
    if not previous:  # no hay anterior, o es cero
        return None
    percent = (number - previous) / abs(previous) * 100
    return percent.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _summary(section: Section, series: list[EvolutionSeries]) -> SectionSummary:
    latest = [one.points[-1].level for one in series if one.points]
    return SectionSummary(
        section=section,
        biomarkers_count=len(series),
        out_of_range_count=sum(level in ("low", "high") for level in latest),
    )
