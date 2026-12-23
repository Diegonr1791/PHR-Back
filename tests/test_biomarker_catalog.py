"""El catálogo general que cargan las migraciones."""

import importlib.util
from collections import Counter, defaultdict
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.lab_text import normalize_name, normalize_unit
from app.models import BIOMARKER_SECTIONS, Biomarker, BiomarkerAlias, BiomarkerUnit


def _load_migration(name: str) -> ModuleType:
    versions = Path(__file__).parent.parent / "alembic" / "versions"
    [path] = versions.glob(f"*_{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SEED = _load_migration("seed_biomarker_catalog")
EXTENSION = _load_migration("extend_biomarker_catalog")
PROTHROMBIN = _load_migration("add_prothrombin_activity_aliases")
NEW_SECTIONS = _load_migration("add_viral_markers_and_immunology")
CATALOG = [
    (
        code,
        name,
        section,
        unit,
        aliases + EXTENSION.NEW_ALIASES.get(code, []) + PROTHROMBIN.NEW_ALIASES.get(code, []),
        units,
    )
    for code, name, section, unit, aliases, units in (
        SEED.CATALOG + EXTENSION.CATALOG + NEW_SECTIONS.CATALOG
    )
]


@pytest.fixture
async def catalog(db_session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """Sesión con el catálogo cargado, también en una base creada sin migraciones."""
    if not await db_session.scalar(select(func.count()).select_from(Biomarker)):
        connection = await db_session.connection()
        await connection.run_sync(SEED.seed)
        await connection.run_sync(EXTENSION.seed)
        await connection.run_sync(PROTHROMBIN.seed)
        await connection.run_sync(NEW_SECTIONS.seed)
    yield db_session


def test_sections_and_size() -> None:
    sections = Counter(section for _, _, section, *_ in CATALOG)

    assert set(sections) == set(BIOMARKER_SECTIONS)
    assert sections == {
        "clinical_chemistry": 20,
        "hematology": 19,
        "hemostasis": 5,
        "viral_markers": 13,
        "immunology": 18,
    }


def test_extension_only_touches_existing_biomarkers() -> None:
    assert set(EXTENSION.NEW_ALIASES) <= {code for code, *_ in SEED.CATALOG}


def test_names_and_units_are_normalized() -> None:
    for code, name, _, unit, aliases, units in CATALOG:
        assert [normalize_name(alias) for alias in aliases] == aliases, code
        assert [normalize_unit(key) for key in units] == list(units), code
        assert len(set(aliases)) == len(aliases), code
        # El nombre que muestra la app también se reconoce al leerlo en un informe.
        shown = name.removesuffix(" (%)")
        assert normalize_name(shown) in aliases, code
        assert Decimal(units[normalize_unit(unit)]) == 1, code


def test_shared_aliases_are_told_apart_by_unit() -> None:
    """Si un nombre apunta a dos análisis, ninguna unidad puede servir para ambos."""
    by_alias: defaultdict[str, list[set[str]]] = defaultdict(list)
    for *_, aliases, units in CATALOG:
        for alias in aliases:
            by_alias[alias].append(set(units))

    for alias, unit_sets in by_alias.items():
        assert len(set.union(*unit_sets)) == sum(map(len, unit_sets)), alias


async def test_catalog_is_loaded(catalog: AsyncSession) -> None:
    codes = await catalog.scalars(select(Biomarker.code).where(Biomarker.user_id.is_(None)))

    assert set(codes) == {code for code, *_ in CATALOG}


@pytest.mark.parametrize(
    ("printed_name", "printed_unit", "code", "value", "expected"),
    [
        ("Glucemia", "mg/dL", "glucose", "97", "97"),
        ("GLUCOSA", "mmol/L", "glucose", "5", "90.08"),
        ("Neutrófilos", "%", "neutrophils_percent", "58", "58"),
        ("Neutrófilos", "/mm³", "neutrophils_absolute", "3800", "3800"),
        ("Leucocitos", "10³/µL", "white_blood_cells", "6.5", "6500"),
        ("Hematíes", "/mm3", "red_blood_cells", "4850000", "4.85"),
        ("R.I.N.", "", "inr", "1.02", "1.02"),
        ("Tiempo de protrombina", "seg", "prothrombin_time", "12.5", "12.5"),
        ("Anti-HBs", "mUI/mL", "anti_hbs", "120", "120"),
        ("HIV 1/2", "S/CO", "hiv", "0.12", "0.12"),
        ("P.C.R.", "mg/dL", "crp", "0.3", "3"),
        ("IgG", "mg/dL", "igg", "1100", "1100"),
        ("APP", "%", "prothrombin_activity", "95", "95"),
        ("Tiempo de protrombina", "%", "prothrombin_activity", "94", "94"),
    ],
)
async def test_finds_and_converts(
    catalog: AsyncSession,
    printed_name: str,
    printed_unit: str,
    code: str,
    value: str,
    expected: str,
) -> None:
    rows = await catalog.execute(
        select(Biomarker.code, BiomarkerUnit.factor)
        .join(BiomarkerAlias, BiomarkerAlias.biomarker_id == Biomarker.id)
        .join(BiomarkerUnit, BiomarkerUnit.biomarker_id == Biomarker.id)
        .where(
            BiomarkerAlias.alias == normalize_name(printed_name),
            BiomarkerUnit.unit == normalize_unit(printed_unit),
        )
    )
    [(found, factor)] = rows.all()

    assert found == code
    assert Decimal(value) * factor == Decimal(expected)
