"""Datos de los gráficos: /v1/evolution."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BIOMARKER_SECTIONS, Biomarker, BiomarkerUnit, MedicalRecord, User
from tests.test_auth import (  # noqa: F401  (make_client y _reset_rate_limit son fixtures)
    _reset_rate_limit,
    assert_error,
    make_client,
    make_user,
)
from tests.test_biomarker_catalog import catalog  # noqa: F401  (fixture)
from tests.test_record_review import biomarker_id, make_result
from tests.test_records import client, make_record, user  # noqa: F401  (fixtures)


async def study(
    db: AsyncSession,
    user: User,  # noqa: F811
    day: date,
    **overrides: Any,
) -> MedicalRecord:
    values = {"status": "confirmed", "confirmed_at": datetime.now(UTC), "study_date": day}
    return await make_record(db, user, **{**values, **overrides})


async def value(
    db: AsyncSession,
    record: MedicalRecord,
    code: str,
    number: str | None,
    unit: str | None = "mg/dL",
    reference: tuple[str | None, str | None] = ("70", "110"),
    **overrides: Any,
) -> None:
    low, high = (Decimal(limit) if limit else None for limit in reference)
    await make_result(
        db,
        record,
        biomarker_id=await biomarker_id(db, code),
        unit_printed=unit,
        value_numeric=Decimal(number) if number else None,
        ref_low=low,
        ref_high=high,
        **{"value_printed": number or "Negativo", **overrides},
    )


async def get(client: AsyncClient, query: str = "") -> dict[str, Any]:  # noqa: F811
    response = await client.get(f"/v1/evolution{query}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def pick(points: list[dict[str, Any]], *fields: str) -> list[tuple[Any, ...]]:
    return [tuple(point[field] for field in fields) for point in points]


async def test_empty(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    assert await get(client) == {
        "section": "clinical_chemistry",
        "sections": [
            {"section": section, "biomarkers_count": 0, "out_of_range_count": 0}
            for section in BIOMARKER_SECTIONS
        ],
        "records": [],
        "series": [],
    }


async def test_series(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    """En orden de fecha, con la referencia de cada estudio y la variación."""
    last = await study(catalog, user, date(2026, 6, 10), laboratory="Otro")
    first = await study(catalog, user, date(2025, 1, 1))
    middle = await study(catalog, user, date(2025, 6, 1))
    await value(catalog, last, "glucose", "97", reference=("70", "95"))
    await value(catalog, first, "glucose", "92")
    await value(catalog, middle, "glucose", "118")
    await value(catalog, middle, "urea", "10", reference=("15", "50"))
    await value(catalog, last, "creatinine", "0.92", reference=(None, None))

    body = await get(client)

    assert [one["code"] for one in body["series"]] == ["glucose", "urea", "creatinine"]
    glucose = body["series"][0]
    assert (glucose["name"], glucose["unit"], glucose["hidden"]) == ("Glucosa", "mg/dL", [])
    assert pick(glucose["points"], "study_date", "value", "ref_high", "level") == [
        ("2025-01-01", 92, 110, "normal"),
        ("2025-06-01", 118, 110, "high"),
        ("2026-06-10", 97, 95, "high"),
    ]
    assert pick(glucose["points"], "change", "change_percent") == [
        (None, None),
        (26, 28.3),
        (-21, -17.8),
    ]
    assert [r["id"] for r in body["records"]] == [str(r.id) for r in (first, middle, last)]
    assert body["records"][2]["laboratory"] == "Otro"
    # Glucosa alta y urea baja; la creatinina no trae referencia.
    assert body["sections"][0] == {
        "section": "clinical_chemistry",
        "biomarkers_count": 3,
        "out_of_range_count": 2,
    }


async def test_sections(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    old = await study(catalog, user, date(2025, 1, 1))
    new = await study(catalog, user, date(2026, 1, 1))
    await value(catalog, old, "glucose", "200")
    await value(catalog, new, "glucose", "90")
    await value(catalog, old, "hemoglobin", "10", "g/dL", ("13", "17"))

    body = await get(client, "?section=hematology")

    assert (body["section"], [one["code"] for one in body["series"]]) == (
        "hematology",
        ["hemoglobin"],
    )
    # Solo los estudios que tienen algo de la sección.
    assert [r["id"] for r in body["records"]] == [str(old.id)]
    # Cuenta el último valor de cada análisis: la glucosa ya volvió a la normalidad.
    assert pick(body["sections"], "biomarkers_count", "out_of_range_count") == [
        (1, 0),
        (1, 1),
        (0, 0),
        (0, 0),
        (0, 0),
    ]


async def test_period(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    old = await study(catalog, user, date(2025, 1, 1))
    new = await study(catalog, user, date(2026, 1, 1))
    await value(catalog, old, "glucose", "100")
    await value(catalog, new, "glucose", "90")
    await value(catalog, old, "urea", "99", reference=("15", "50"))

    body = await get(client, "?from=2026-01-01")

    [glucose] = body["series"]
    # La variación es contra el estudio anterior, aunque no se vea.
    assert pick(glucose["points"], "value", "change", "change_percent") == [(90, -10, -10)]
    assert [r["id"] for r in body["records"]] == [str(new.id)]
    assert body["sections"][0]["out_of_range_count"] == 0


async def test_converts_units(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    first = await study(catalog, user, date(2025, 1, 1))
    second = await study(catalog, user, date(2026, 1, 1))
    await value(
        catalog, first, "white_blood_cells", "6.5", "x10³/µL", ("4", "10"), value_printed="6,5"
    )
    await value(catalog, second, "white_blood_cells", "7000", "/mm³", ("4000", "10000"))

    [wbc] = (await get(client, "?section=hematology"))["series"]

    assert pick(wbc["points"], "value", "ref_low", "ref_high", "level", "change") == [
        (6500, 4000, 10000, "normal", None),
        (7000, 4000, 10000, "normal", 500),
    ]
    assert (wbc["points"][0]["value_printed"], wbc["points"][0]["unit_printed"]) == (
        "6,5",
        "x10³/µL",
    )


async def test_hidden_values(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    """No se inventa un número ni una conversión: se avisa qué quedó afuera."""
    days = [date(2025, month, 1) for month in (1, 2, 3, 4)]
    records = [await study(catalog, user, day) for day in days]
    await value(catalog, records[0], "glucose", "100")
    await value(catalog, records[1], "glucose", None, value_printed="< 10")
    await value(catalog, records[2], "glucose", "5", "g/mL")
    await value(catalog, records[3], "glucose", "110")
    await value(catalog, records[3], "urea", None)

    body = await get(client)

    glucose, urea = body["series"]
    assert pick(glucose["hidden"], "study_date", "value_printed", "reason") == [
        ("2025-02-01", "< 10", "not_numeric"),
        ("2025-03-01", "5", "unknown_unit"),
    ]
    assert pick(glucose["points"], "value", "change") == [(100, None), (110, 10)]
    assert (urea["points"], len(urea["hidden"])) == ([], 1)
    assert len(body["records"]) == 4


async def test_percentage_without_unit(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
) -> None:
    record = await study(catalog, user, date(2026, 1, 1))
    await value(catalog, record, "hematocrit", "43", None, value_printed="43 %")

    [hematocrit] = (await get(client, "?section=hematology"))["series"]

    assert pick(hematocrit["points"], "value") == [(43,)]


async def test_change_from_zero(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    for month, number in ((1, "0"), (2, "2")):
        await value(catalog, await study(catalog, user, date(2026, month, 1)), "glucose", number)

    [glucose] = (await get(client))["series"]

    assert pick(glucose["points"], "change", "change_percent") == [(None, None), (2, None)]


async def test_own_biomarker(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    own = Biomarker(
        user_id=user.id, name="TSH", section="clinical_chemistry", canonical_unit="µUI/mL"
    )
    catalog.add(own)
    await catalog.flush()
    catalog.add(BiomarkerUnit(biomarker_id=own.id, unit="uui/ml", factor=Decimal(1)))
    record = await study(catalog, user, date(2026, 1, 1))
    await make_result(
        catalog, record, biomarker_id=own.id, unit_printed="uUI/mL", value_numeric=Decimal("2.5")
    )

    [tsh] = (await get(client))["series"]

    assert (tsh["code"], tsh["name"], tsh["points"][0]["value"]) == (None, "TSH", 2.5)


async def test_only_confirmed_and_own(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
) -> None:
    now, day = datetime.now(UTC), date(2026, 1, 1)
    stranger = await make_user(catalog)
    cases: list[tuple[User, dict[str, Any]]] = [
        (stranger, {}),
        (user, {"status": "needs_review"}),
        (user, {"deleted_at": now}),
    ]
    for owner, overrides in cases:
        await value(catalog, await study(catalog, owner, day, **overrides), "glucose", "300")
    record = await study(catalog, user, day)
    await value(catalog, record, "glucose", "300", deleted_at=now)
    await make_result(catalog, record, name_printed="Sin reconocer", value_numeric=Decimal(1))

    body = await get(client)

    assert (body["series"], body["records"]) == ([], [])


@pytest.mark.parametrize("query", ["section=urine", "from=ayer"])
async def test_invalid_query(client: AsyncClient, user: User, query: str) -> None:  # noqa: F811
    assert_error(await client.get(f"/v1/evolution?{query}"), 422, "validation_error")


async def test_requires_login(client: AsyncClient) -> None:  # noqa: F811
    assert_error(await client.get("/v1/evolution"), 401, "not_authenticated")


async def percent_series(
    client: AsyncClient,  # noqa: F811
) -> dict[str, tuple[list[Any], list[Any]]]:
    body = await get(client, "?section=hemostasis")
    return {
        one["name"]: (
            pick(one["points"], "value", "ref_low", "ref_high", "level"),
            pick(one["hidden"], "reason"),
        )
        for one in body["series"]
    }


@pytest.mark.parametrize("code", ["prothrombin_activity", "prothrombin_time", "aptt"])
@pytest.mark.parametrize(
    ("unit", "printed", "reference"),
    [
        ("%", "95", "70 - 130"),
        ("% act.", "95", "70 - 130"),
        (None, "95 %", "70 - 130"),
        (None, "95", "70-130%"),
    ],
)
async def test_prothrombin_percentage(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
    code: str,
    unit: str | None,
    printed: str,
    reference: str,
) -> None:
    """Va en el gráfico del porcentaje aunque se haya elegido el análisis en segundos."""
    record = await study(catalog, user, date(2026, 1, 1))
    await value(
        catalog, record, code, "95", unit, ("70", "130"),
        name_printed="APP", value_printed=printed, reference_printed=reference,
    )  # fmt: skip

    assert await percent_series(client) == {"Protrombina (%)": ([(95, 70, 130, "normal")], [])}


async def test_percentage_does_not_replace_another_result(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
) -> None:
    record = await study(catalog, user, date(2026, 1, 1))
    await value(catalog, record, "prothrombin_activity", "95", "%", ("70", "130"))
    await value(catalog, record, "prothrombin_time", "80", "%", ("70", "130"))

    assert await percent_series(client) == {
        "Protrombina (%)": ([(95, 70, 130, "normal")], []),
        "Tiempo de protrombina": ([], [("unknown_unit",)]),
    }


async def test_percentage_with_missing_unit(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
) -> None:
    """Sin unidad se toma como porcentaje, salvo que pueda ser una fracción."""
    first = await study(catalog, user, date(2026, 1, 1))
    second = await study(catalog, user, date(2026, 2, 1))
    for record, number in ((first, "95"), (second, "0.95")):
        await value(
            catalog, record, "prothrombin_activity", number, None, (None, None),
            name_printed="APP", reference_printed=None,
        )  # fmt: skip

    assert await percent_series(client) == {
        "Protrombina (%)": ([(95, None, None, None)], [("unknown_unit",)])
    }


@pytest.mark.parametrize("own_unit", ["", "%", "%act"])
async def test_own_percentage(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
    own_unit: str,
) -> None:
    own = Biomarker(user_id=user.id, name="APP", section="hemostasis", canonical_unit=own_unit)
    catalog.add(own)
    await catalog.flush()
    catalog.add(BiomarkerUnit(biomarker_id=own.id, unit=own_unit, factor=Decimal(1)))
    record = await study(catalog, user, date(2026, 1, 1))
    await make_result(
        catalog, record, biomarker_id=own.id, name_printed="APP", value_printed="95",
        unit_printed="%", value_numeric=Decimal(95), ref_low=Decimal(70), ref_high=Decimal(130),
    )  # fmt: skip

    assert await percent_series(client) == {"APP": ([(95, 70, 130, "normal")], [])}


async def test_text_results(client: AsyncClient, user: User, catalog: AsyncSession) -> None:  # noqa: F811
    """Un marcador que se informa con palabras igual figura en su sección."""
    record = await study(catalog, user, date(2026, 1, 1))
    await value(
        catalog, record, "hbsag", None, None, (None, None), value_printed="No reactivo"
    )  # fmt: skip
    await value(catalog, record, "crp", "0.3", "mg/dL", (None, "0.5"))

    viral = await get(client, "?section=viral_markers")
    [hbsag] = viral["series"]
    [crp] = (await get(client, "?section=immunology"))["series"]

    assert hbsag["points"] == []
    assert pick(hbsag["hidden"], "value_printed", "reason") == [("No reactivo", "not_numeric")]
    assert len(viral["records"]) == 1
    assert pick(crp["points"], "value", "ref_high", "level") == [(3, 5, "normal")]
