"""Controles sobre lo que leyó la IA: reconoce cada análisis, convierte y marca lo dudoso.

No corrige nada ni descarta filas: deja todo a la vista para que el usuario lo revise.
"""

import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.lab_text import normalize_name, normalize_unit, result_unit
from app.core.lab_values import (
    detect_decimal_mark,
    parse_reference,
    parse_value,
    value_in_text,
)
from app.core.reader import Report, ReportRow
from app.models import Biomarker, BiomarkerAlias, BiomarkerUnit

# "Glucosa" o "Leucocitos" en orina no son los mismos análisis que en sangre.
_OTHER_SAMPLES = re.compile(r"\b(orina|urinari[oa]|sedimento|materia fecal|heces|liquido|lcr)\b")
_MIN_ALIAS_IN_TEXT = 4
_MAX_ALIAS_WORDS = 6


@dataclass
class CatalogEntry:
    id: uuid.UUID
    name: str
    units: set[str] = field(default_factory=set)


@dataclass
class Catalog:
    """El catálogo que ve una persona: el general más sus análisis y nombres propios."""

    entries: dict[uuid.UUID, CatalogEntry]
    general_aliases: dict[str, set[uuid.UUID]]
    own_aliases: dict[str, set[uuid.UUID]]

    def find(self, name: str) -> list[CatalogEntry]:
        ids = self.own_aliases.get(name) or self.general_aliases.get(name) or set()
        return [self.entries[id_] for id_ in ids]

    def measured_in(self, unit: str, name: str, chosen: uuid.UUID) -> CatalogEntry | None:
        """El análisis que se mide en esa unidad, si el elegido no lo hace.

        Primero el que se llama como está impreso ("APP"), y si no el que comparte nombre con el
        elegido: "Tiempo de protrombina" es uno en segundos y otro en porcentaje.
        """
        named = {id_ for alias in _names(name) for id_ in self.general_aliases.get(alias, ())}
        related = {id_ for ids in self.general_aliases.values() if chosen in ids for id_ in ids}
        for ids in (named, related):
            accepting = [self.entries[id_] for id_ in ids if unit in self.entries[id_].units]
            if len(accepting) == 1:
                return accepting[0]
        return None


@dataclass(frozen=True)
class ReviewedRow:
    biomarker_id: uuid.UUID | None
    name_printed: str
    value_printed: str
    unit_printed: str | None
    reference_printed: str | None
    value_numeric: Decimal | None
    ref_low: Decimal | None
    ref_high: Decimal | None
    issues: list[str]


@dataclass(frozen=True)
class Review:
    rows: list[ReviewedRow]
    warnings: list[dict[str, str]]


async def load_catalog(db: AsyncSession, user_id: uuid.UUID) -> Catalog:
    entries = {
        id_: CatalogEntry(id_, name)
        for id_, name in await db.execute(
            select(Biomarker.id, Biomarker.name).where(
                or_(Biomarker.user_id.is_(None), Biomarker.user_id == user_id)
            )
        )
    }
    for id_, unit in await db.execute(
        select(BiomarkerUnit.biomarker_id, BiomarkerUnit.unit).where(
            BiomarkerUnit.biomarker_id.in_(entries)
        )
    ):
        entries[id_].units.add(normalize_unit(unit))
    general: defaultdict[str, set[uuid.UUID]] = defaultdict(set)
    own: defaultdict[str, set[uuid.UUID]] = defaultdict(set)
    for id_, alias, owner in await db.execute(
        select(BiomarkerAlias.biomarker_id, BiomarkerAlias.alias, BiomarkerAlias.user_id).where(
            BiomarkerAlias.biomarker_id.in_(entries),
            or_(BiomarkerAlias.user_id.is_(None), BiomarkerAlias.user_id == user_id),
        )
    ):
        (general if owner is None else own)[alias].add(id_)
    return Catalog(entries, dict(general), dict(own))


def _names(printed: str) -> Iterable[str]:
    """El nombre completo y, si no se reconoce, sin lo que va entre paréntesis (el método)."""
    yield normalize_name(printed)
    yield normalize_name(re.sub(r"\([^)]*\)", " ", printed))


def _match(row: ReportRow, catalog: Catalog) -> tuple[uuid.UUID | None, list[str]]:
    if _OTHER_SAMPLES.search(normalize_name(f"{row.section or ''} {row.raw_name}")):
        return None, ["unknown_biomarker"]
    candidates = next((found for name in _names(row.raw_name) if (found := catalog.find(name))), [])
    unit = result_unit(row.raw_name, row.raw_value, row.raw_unit, row.raw_reference)
    accepting = [entry for entry in candidates if unit in entry.units]
    if len(accepting) == 1:
        return accepting[0].id, []
    if len(candidates) == 1:
        # Sin número ("Muestra hemolizada") tampoco hay unidad que controlar.
        has_number = re.search(r"\d", row.raw_value) is not None
        if has_number and (other := catalog.measured_in(unit, row.raw_name, candidates[0].id)):
            return other.id, []
        return candidates[0].id, ["unusual_unit"] if has_number else []
    return None, ["unknown_biomarker"]


def _printed_analyses(text: str, catalog: Catalog) -> Iterable[tuple[str, list[CatalogEntry]]]:
    """Análisis del catálogo que el PDF nombra al empezar un renglón con números."""
    in_other_sample = False
    for line in text.splitlines():
        name = normalize_name(line)
        if not re.search(r"\d", line):  # un título de sección
            in_other_sample = bool(_OTHER_SAMPLES.search(name)) or (in_other_sample and not name)
            continue
        if in_other_sample or _OTHER_SAMPLES.search(name):
            continue
        words = name.split()
        for length in range(min(len(words), _MAX_ALIAS_WORDS), 0, -1):
            alias = " ".join(words[:length])
            entries = catalog.find(alias)
            # Un nombre corto ("k", "tp") solo cuenta si después viene el resultado.
            has_value = length < len(words) and words[length][0].isdigit()
            if entries and (has_value or len(alias) >= _MIN_ALIAS_IN_TEXT):
                yield alias, entries
                break


def _missing_rows(text: str, report: Report, catalog: Catalog) -> list[str]:
    """Análisis que están en el texto del PDF y la IA no devolvió."""
    read_names = [normalize_name(row.raw_name) for row in report.rows]
    matched = {
        entry.id
        for row in report.rows
        for name in _names(row.raw_name)
        for entry in catalog.find(name)
    }
    printed = Counter(alias for alias, _ in _printed_analyses(text, catalog))
    missing: dict[str, None] = {}  # conserva el orden y no repite
    for alias, entries in _printed_analyses(text, catalog):
        # "Neutrófilos" puede estar dos veces, en porcentaje y en valor absoluto.
        read = sum(name == alias or name.startswith(alias + " ") for name in read_names)
        known = read > 0 or any(entry.id in matched for entry in entries)
        if not known or (len(entries) > 1 and read < min(printed[alias], len(entries))):
            missing[entries[0].name if len(entries) == 1 else alias.capitalize()] = None
    return list(missing)


def review_report(report: Report, texts: Sequence[str | None], catalog: Catalog) -> Review:
    """`texts` es el texto de cada archivo, o None si no tiene (foto o PDF escaneado)."""
    mark = detect_decimal_mark(
        text for row in report.rows for text in (row.raw_value, row.raw_reference)
    )
    has_all_text = all(texts)
    full_text = "\n".join(text for text in texts if text)
    matches = [_match(row, catalog) for row in report.rows]
    repeated = Counter(biomarker_id for biomarker_id, _ in matches if biomarker_id)

    rows = []
    for row, (biomarker_id, match_issues) in zip(report.rows, matches, strict=True):
        issues = list(match_issues)
        number = parse_value(row.raw_value, mark)
        if number.ambiguous:
            issues.append("ambiguous_number")
        if biomarker_id is not None and repeated[biomarker_id] > 1:
            issues.append("duplicate_biomarker")
        if has_all_text and not value_in_text(row.raw_value, full_text):
            issues.append("value_not_in_text")
        low, high = parse_reference(row.raw_reference, row.raw_unit, mark)
        rows.append(
            ReviewedRow(
                biomarker_id=biomarker_id,
                name_printed=row.raw_name,
                value_printed=row.raw_value,
                unit_printed=row.raw_unit,
                reference_printed=row.raw_reference,
                value_numeric=number.value,
                ref_low=low,
                ref_high=high,
                issues=issues,
            )
        )

    warnings = [
        {"code": "missing_row", "name": name} for name in _missing_rows(full_text, report, catalog)
    ]
    if not has_all_text:
        warnings.append({"code": "no_text"})
    return Review(rows, warnings)
