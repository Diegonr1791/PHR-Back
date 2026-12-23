"""Controles sobre lo que leyó la IA, con el catálogo general cargado."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.reader import Report, ReportRow
from app.models import Biomarker, BiomarkerAlias, BiomarkerUnit
from app.services.lab_review import Catalog, load_catalog, review_report
from tests.test_auth import make_user
from tests.test_biomarker_catalog import catalog as loaded  # noqa: F401  (fixture)


@pytest.fixture
async def catalog(loaded: AsyncSession) -> Catalog:  # noqa: F811
    return await load_catalog(loaded, uuid.uuid4())


def row(name: str, value: str, unit: str | None = "mg/dL", **overrides: str | None) -> ReportRow:
    data = {"section": "Química", "raw_reference": None, **overrides}
    return ReportRow(raw_name=name, raw_value=value, raw_unit=unit, page=1, **data)


def report(*rows: ReportRow) -> Report:
    return Report(study_date=None, institution=None, rows=list(rows))


def matched(catalog: Catalog, item: ReportRow) -> tuple[str | None, list[str]]:
    [reviewed] = review_report(report(item), [None], catalog).rows
    name = catalog.entries[reviewed.biomarker_id].name if reviewed.biomarker_id else None
    return name, reviewed.issues


@pytest.mark.parametrize(
    ("item", "name", "issues"),
    [
        (row("Glucemia", "97"), "Glucosa", []),
        (row("Glucosa (método enzimático)", "97"), "Glucosa", []),
        (row("Glucosa", "97", "ng/L"), "Glucosa", ["unusual_unit"]),
        (row("Potasio", "Muestra hemolizada", None), "Potasio", []),
        (row("Neutrófilos", "58", "%"), "Neutrófilos (%)", []),
        (row("Neutrófilos %", "58", None), "Neutrófilos (%)", []),
        (row("Neutrófilos", "3.800", "/mm³"), "Neutrófilos (absoluto)", ["ambiguous_number"]),
        (row("Neutrófilos", "58", None), None, ["unknown_biomarker"]),
        (row("Tiempo de protrombina", "94", "%"), "Protrombina (%)", []),
        (row("APP", "95", "%"), "Protrombina (%)", []),
        (row("A.P.P.", "95", None, raw_reference="70 - 130 %"), "Protrombina (%)", []),
        (row("Protrombina", "12,5", "seg"), "Tiempo de protrombina", []),
        (row("HBsAg", "No reactivo", None), "Hepatitis B: HBsAg", []),
        (row("Factor reumatoideo", "< 10", "UI/mL"), "Factor reumatoideo", []),
        (row("TSH", "1,2", "uUI/mL"), None, ["unknown_biomarker"]),
        (row("Glucosa", "10", section="Orina completa"), None, ["unknown_biomarker"]),
        (row("Glucosa en orina", "10"), None, ["unknown_biomarker"]),
    ],
)
def test_matches_biomarker(
    catalog: Catalog, item: ReportRow, name: str | None, issues: list[str]
) -> None:
    assert matched(catalog, item) == (name, issues)


async def test_own_names_only_for_their_owner(loaded: AsyncSession) -> None:  # noqa: F811
    owner, other = await make_user(loaded), await make_user(loaded)
    own = Biomarker(
        user_id=owner.id, name="TSH", section="clinical_chemistry", canonical_unit="uUI/mL"
    )
    loaded.add(own)
    await loaded.flush()
    glucose = await loaded.scalar(select(Biomarker.id).where(Biomarker.code == "glucose"))
    loaded.add_all(
        [
            BiomarkerAlias(biomarker_id=own.id, user_id=owner.id, alias="tsh"),
            BiomarkerUnit(biomarker_id=own.id, unit="uui/ml", factor=Decimal(1)),
            BiomarkerAlias(biomarker_id=glucose, user_id=owner.id, alias="azucar"),
        ]
    )
    await loaded.flush()
    tsh, sugar = row("TSH", "1,2", "uUI/mL"), row("Azúcar", "97")

    mine = await load_catalog(loaded, owner.id)
    assert matched(mine, tsh) == ("TSH", [])
    assert matched(mine, sugar) == ("Glucosa", [])
    theirs = await load_catalog(loaded, other.id)
    assert matched(theirs, tsh) == (None, ["unknown_biomarker"])
    assert matched(theirs, sugar) == (None, ["unknown_biomarker"])


def test_numbers_use_the_whole_report(catalog: Catalog) -> None:
    """La creatinina con coma decimal dice cómo leer el punto de los leucocitos."""
    review = review_report(
        report(
            row("Creatinina", "1,28", raw_reference="0,70 - 1,20"),
            row("Leucocitos", "6.500", "/mm³", raw_reference="4.000 - 10.000"),
        ),
        [None],
        catalog,
    )

    assert [(r.value_numeric, r.ref_low, r.ref_high, r.issues) for r in review.rows] == [
        (Decimal("1.28"), Decimal("0.70"), Decimal("1.20"), []),
        (Decimal("6500"), Decimal("4000"), Decimal("10000"), []),
    ]


def test_duplicates(catalog: Catalog) -> None:
    review = review_report(
        report(row("Glucosa", "97"), row("Glucemia", "98"), row("Urea", "30")), [None], catalog
    )

    assert [r.issues for r in review.rows] == [["duplicate_biomarker"]] * 2 + [[]]


TEXT = """Laboratorio Inventado
Glucosa 97 mg/dL 70 - 110
VCM 88 fL
Neutrófilos 58 %
Neutrófilos 3800 /mm³
Comentario: Colesterol en control
"""
FULL = [
    row("Glucosa", "97"),
    row("VCM", "88", "fL"),
    row("Neutrófilos", "58", "%"),
    row("Neutrófilos", "3800", "/mm³"),
]


def test_nothing_to_warn_about(catalog: Catalog) -> None:
    review = review_report(report(*FULL), [TEXT], catalog)

    assert review.warnings == []
    assert all(r.issues == [] for r in review.rows)


@pytest.mark.parametrize(
    ("skipped", "name"), [(0, "Glucosa"), (1, "VCM"), (2, "Neutrofilos"), (3, "Neutrofilos")]
)
def test_missing_row(catalog: Catalog, skipped: int, name: str) -> None:
    rows = FULL[:skipped] + FULL[skipped + 1 :]

    review = review_report(report(*rows), [TEXT], catalog)

    assert review.warnings == [{"code": "missing_row", "name": name}]


def test_other_samples_are_not_missing(catalog: Catalog) -> None:
    text = TEXT + "Orina completa\nHemoglobina 10\nUrea 20\n"

    assert review_report(report(*FULL), [text], catalog).warnings == []


def test_value_not_in_text(catalog: Catalog) -> None:
    rows = [row("Glucosa", "79"), *FULL[1:]]

    review = review_report(report(*rows), [TEXT], catalog)

    assert [r.issues for r in review.rows] == [["value_not_in_text"], [], [], []]


def test_without_text_only_warns(catalog: Catalog) -> None:
    """Una foto no se puede contrastar: no se marca cada valor, se avisa una vez."""
    review = review_report(report(row("Glucosa", "79"), *FULL[1:]), [TEXT, None], catalog)

    assert review.warnings == [{"code": "no_text"}]
    assert all(r.issues == [] for r in review.rows)


@pytest.mark.parametrize("unit_in_value", [False, True])
async def test_hemostasis_report(loaded: AsyncSession, unit_in_value: bool) -> None:  # noqa: F811
    """T.P., APP y RIN en el mismo informe, aunque antes se haya asignado mal el APP."""
    person = await make_user(loaded)
    aptt = await loaded.scalar(select(Biomarker.id).where(Biomarker.code == "aptt"))
    loaded.add(BiomarkerAlias(biomarker_id=aptt, user_id=person.id, alias="app"))
    await loaded.flush()
    catalog = await load_catalog(loaded, person.id)
    activity = ("95 %", None) if unit_in_value else ("95", "%")

    review = review_report(
        report(
            row("T.P.", "13,1", "seg.", raw_reference="12.0 - 16.5 seg."),
            row("APP", *activity, raw_reference="70 - 130 %"),
            row("RIN", "1,05", None, raw_reference="0,80 - 1,20"),
        ),
        [None],
        catalog,
    )

    assert [
        (catalog.entries[r.biomarker_id].name, r.value_numeric, r.ref_low, r.ref_high, r.issues)
        for r in review.rows
        if r.biomarker_id
    ] == [
        ("Tiempo de protrombina", Decimal("13.1"), Decimal("12.0"), Decimal("16.5"), []),
        ("Protrombina (%)", Decimal(95), Decimal(70), Decimal(130), []),
        ("RIN", Decimal("1.05"), Decimal("0.80"), Decimal("1.20"), []),
    ]
