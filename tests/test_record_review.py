"""Revisar y confirmar, listar, eliminar y recuperar estudios; catálogo de análisis."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.reader import Report, ReportRow
from app.models import Biomarker, BiomarkerAlias, ExtractionRun, LabResult, MedicalRecord, User
from app.services.lab_review import load_catalog, review_report
from tests.test_auth import (  # noqa: F401  (make_client y _reset_rate_limit son fixtures)
    _reset_rate_limit,
    assert_error,
    csrf,
    login_as,
    make_client,
    make_user,
)
from tests.test_biomarker_catalog import catalog  # noqa: F401  (fixture)
from tests.test_records import client, make_record, user  # noqa: F401  (fixtures)

TODAY = datetime.now(UTC).date()


async def biomarker_id(db: AsyncSession, code: str) -> uuid.UUID:
    found = await db.scalar(select(Biomarker.id).where(Biomarker.code == code))
    assert found is not None
    return found


async def make_result(db: AsyncSession, record: MedicalRecord, **overrides: Any) -> LabResult:
    values = {"position": 1, "name_printed": "Glucosa", "value_printed": "97", "source": "ai"}
    result = LabResult(record_id=record.id, **{**values, **overrides})
    db.add(result)
    await db.flush()
    return result


def row(**overrides: Any) -> dict[str, Any]:
    return {
        "name_printed": "Glucosa",
        "value_printed": "97",
        "unit_printed": "mg/dL",
        "reference_printed": "70 - 110",
        "value_numeric": 97,
        "ref_low": 70,
        "ref_high": 110,
        **overrides,
    }


def review(*rows: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    return {
        "revision": 0,
        "study_date": "2026-06-10",
        "laboratory": "Laboratorio Inventado",
        "notes": None,
        "results": list(rows) or [row()],
        **overrides,
    }


async def put(client: AsyncClient, record: MedicalRecord, body: dict[str, Any]) -> Response:  # noqa: F811
    return await client.put(f"/v1/records/{record.id}", json=body)


@pytest.fixture
async def record(db_session: AsyncSession, user: User) -> MedicalRecord:  # noqa: F811
    return await make_record(db_session, user, status="needs_review")


# --- Confirmar --------------------------------------------------------------------


async def test_confirm(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    catalog: AsyncSession,  # noqa: F811
) -> None:
    """Corrige una fila, agrega otra y quita la tercera, todo junto."""
    glucose = await biomarker_id(catalog, "glucose")
    fixed = await make_result(
        catalog, record, biomarker_id=glucose, value_printed="79", issues=["value_not_in_text"]
    )
    removed = await make_result(catalog, record, position=2, name_printed="Página 1")
    catalog.add(
        ExtractionRun(
            record_id=record.id,
            model="m",
            prompt_version="1",
            status="succeeded",
            warnings=[{"code": "no_text"}],
        )
    )
    await catalog.flush()
    assert (await client.get(f"/v1/records/{record.id}")).json()["warnings"] != []

    response = await put(
        client,
        record,
        review(
            row(name_printed=" Análisis raro ", value_printed="< 0,5", value_numeric=None),
            row(id=str(fixed.id), biomarker_id=str(glucose), value_numeric="118.5"),
            notes=" En ayunas ",
            laboratory="",
        ),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["revision"], body["study_date"]) == ("confirmed", 1, "2026-06-10")
    assert (body["notes"], body["laboratory"], body["warnings"]) == ("En ayunas", None, [])
    added, edited = body["results"]
    assert (added["name_printed"], added["source"], added["level"]) == (
        "Análisis raro",
        "manual",
        None,
    )
    assert (edited["id"], edited["source"], edited["position"]) == (str(fixed.id), "ai", 2)
    assert (edited["value_numeric"], edited["level"], edited["issues"]) == (118.5, "high", [])
    assert body == (await client.get(f"/v1/records/{record.id}")).json()
    await catalog.refresh(removed)
    assert removed.deleted_at is not None
    assert record.confirmed_at is not None


async def test_edit_confirmed(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    db_session: AsyncSession,
) -> None:
    first = (await put(client, record, review())).json()
    confirmed_at = record.confirmed_at

    response = await put(
        client,
        record,
        review(row(id=first["results"][0]["id"], value_numeric=60), revision=1),
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["revision"], body["results"][0]["level"]) == (2, "low")
    assert body["results"][0]["id"] == first["results"][0]["id"]
    assert body["results"][0]["source"] == "manual"
    await db_session.refresh(record)
    assert record.confirmed_at == confirmed_at


async def test_manual_after_failed_reading(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
) -> None:
    record.status = "failed"

    response = await put(client, record, review())

    assert (response.json()["status"], response.json()["error_code"]) == ("confirmed", None)


@pytest.mark.parametrize("status", ["draft", "processing"])
async def test_confirm_in_wrong_status(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    status: str,
) -> None:
    record.status = status

    assert_error(await put(client, record, review()), 409, "invalid_record_status")


async def test_another_tab_saved_first(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
) -> None:
    assert (await put(client, record, review())).status_code == 200

    assert_error(await put(client, record, review()), 409, "record_changed")


async def test_unknown_row(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    user: User,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    """Ni una fila de otro estudio, ni una ya quitada, ni la misma dos veces."""
    other = await make_result(db_session, await make_record(db_session, user))
    removed = await make_result(db_session, record, deleted_at=datetime.now(UTC))
    own = await make_result(db_session, record)
    path = f"/v1/records/{record.id}"
    cases = [[str(other.id)], [str(removed.id)], [str(own.id), str(own.id)]]
    await db_session.commit()

    for ids in cases:
        response = await client.put(path, json=review(*[row(id=id_) for id_ in ids]))
        assert_error(response, 409, "record_changed")
        await db_session.rollback()  # como al cerrar la sesión de cada petición


@pytest.mark.parametrize(
    ("study_date", "code"),
    [
        (None, "study_date_required"),
        ((TODAY + timedelta(days=1)).isoformat(), "study_date_in_future"),
    ],
)
async def test_study_date(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    study_date: str | None,
    code: str,
) -> None:
    assert_error(await put(client, record, review(study_date=study_date)), 422, code)


async def test_biomarker_errors(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    catalog: AsyncSession,  # noqa: F811
) -> None:
    glucose = str(await biomarker_id(catalog, "glucose"))
    stranger = await make_user(catalog)
    foreign = Biomarker(
        user_id=stranger.id, name="TSH", section="clinical_chemistry", canonical_unit=""
    )
    catalog.add(foreign)
    await catalog.commit()

    for unknown in (uuid.uuid4(), foreign.id):
        response = await put(client, record, review(row(biomarker_id=str(unknown))))
        assert_error(response, 404, "biomarker_not_found")
    twice = review(row(biomarker_id=glucose), row(biomarker_id=glucose))
    assert_error(await put(client, record, twice), 422, "duplicate_biomarker")


@pytest.mark.parametrize(
    "body",
    [
        review(results=[]),
        review(row(name_printed=" ")),
        review(row(value_printed="")),
        review(row(value_printed="9\x007")),
        review(row(unit_printed="u\x00")),
        review(row(unit_printed="u" * 51)),
        review(row(ref_low=110, ref_high=70)),
        review(row(value_numeric="NaN")),
        review(row(value_numeric="1e30")),
        review(notes="\x00"),
        review(study_date="10/06/2026"),
        {"study_date": "2026-06-10", "results": [row()]},
    ],
)
async def test_invalid_body(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    body: dict[str, Any],
) -> None:
    assert_error(await put(client, record, body), 422, "validation_error")


async def test_what_was_read_can_be_saved_unchanged(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    db_session: AsyncSession,
) -> None:
    """Los números van y vuelven por JSON sin perder precisión."""
    result = await make_result(
        db_session, record, value_numeric=Decimal("0.1234567"), ref_high=Decimal("4850000")
    )
    [read] = (await client.get(f"/v1/records/{record.id}")).json()["results"]

    response = await put(client, record, review(read))

    assert response.status_code == 200
    await db_session.refresh(result)
    assert (result.value_numeric, result.ref_high) == (Decimal("0.1234567"), Decimal("4850000"))


# --- Nombres aprendidos -----------------------------------------------------------


async def find(db: AsyncSession, user: User, name: str) -> uuid.UUID | None:  # noqa: F811
    item = ReportRow(
        section=None, raw_name=name, raw_value="97", raw_unit="mg/dL", raw_reference=None, page=1
    )
    report = Report(study_date=None, institution=None, rows=[item])
    return review_report(report, [None], await load_catalog(db, user.id)).rows[0].biomarker_id


async def test_learns_the_name(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
) -> None:
    glucose, urea = await biomarker_id(catalog, "glucose"), await biomarker_id(catalog, "urea")
    result = await make_result(catalog, record, name_printed="Azúcar en sangre")
    item = row(id=str(result.id), name_printed="Azúcar en sangre")

    await put(client, record, review({**item, "biomarker_id": str(urea)}))
    assert await find(catalog, user, "AZUCAR EN SANGRE") == urea
    assert await find(catalog, await make_user(catalog), "AZUCAR EN SANGRE") is None

    # Se había equivocado: vale la última corrección.
    await put(client, record, review({**item, "biomarker_id": str(glucose)}, revision=1))
    assert await find(catalog, user, "AZUCAR EN SANGRE") == glucose


async def test_does_not_learn(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
) -> None:
    """Ni nombres ya conocidos, ni los que escribió el usuario."""
    codes = ("glucose", "urea", "creatinine")
    glucose, urea, creatinine = [str(await biomarker_id(catalog, code)) for code in codes]
    known = await make_result(catalog, record, name_printed="Glucemia")
    renamed = await make_result(catalog, record, name_printed="Xyz")

    response = await put(
        client,
        record,
        review(
            row(id=str(known.id), name_printed="Glucemia", biomarker_id=glucose),
            row(id=str(renamed.id), name_printed="Otro nombre", biomarker_id=urea),
            row(name_printed="Agregado a mano", biomarker_id=creatinine),
        ),
    )

    assert response.status_code == 200
    assert (await catalog.scalars(select(BiomarkerAlias).filter_by(user_id=user.id))).all() == []


# --- Lista ------------------------------------------------------------------------


async def test_list(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    now = datetime.now(UTC)
    old = await make_record(
        db_session, user, status="confirmed", study_date=date(2025, 1, 1), confirmed_at=now
    )
    new = await make_record(
        db_session, user, status="needs_review", study_date=date(2026, 1, 1), laboratory="Lab"
    )
    draft = await make_record(db_session, user)
    deleted = await make_record(db_session, user, deleted_at=now)
    await make_record(db_session, await make_user(db_session))
    limits = {"ref_low": Decimal(70), "ref_high": Decimal(110)}
    for item, value, extra in [
        (old, 60, {}),
        (old, 120, {}),
        (old, 110, {}),
        (old, 120, {"deleted_at": now}),
        (old, None, {}),
        (new, 60, {}),
    ]:
        await make_result(db_session, item, value_numeric=value, **limits, **extra)
    await make_result(db_session, old, value_numeric=Decimal(300), ref_high=Decimal(200))

    body = (await client.get("/v1/records")).json()

    assert [item["id"] for item in body["items"]] == [str(r.id) for r in (draft, new, old)]
    assert [item["out_of_range_count"] for item in body["items"]] == [None, None, 3]
    assert body["items"][1]["laboratory"] == "Lab"
    assert (body["total"], body["page"], body["page_size"]) == (3, 1, 20)

    second = (await client.get("/v1/records?page=2&page_size=2")).json()
    assert ([item["id"] for item in second["items"]], second["total"]) == ([str(old.id)], 3)

    trash = (await client.get("/v1/records?deleted=true")).json()
    assert [item["id"] for item in trash["items"]] == [str(deleted.id)]
    assert trash["items"][0]["deleted_at"] is not None


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("sort=study_date&order=asc", "bcad"),
        ("sort=study_date", "dacb"),
        # "Cordoba" y "CÓRDOBA" son lo mismo: entre ellas manda la fecha.
        ("sort=laboratory&order=asc", "cbad"),
        ("sort=laboratory", "acbd"),
        ("sort=out_of_range_count", "bcda"),
        ("sort=out_of_range_count&order=asc", "cbda"),
        ("sort=created_at&order=asc", "abcd"),
        ("sort=created_at", "dcba"),
        ("sort=status&order=asc", "dacb"),
        ("sort=status", "cbad"),
        ("sort=created_at&order=asc&page=2&page_size=2", "cd"),
    ],
)
async def test_list_sorted(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    db_session: AsyncSession,
    query: str,
    expected: str,
) -> None:
    now = datetime.now(UTC)
    rows: dict[str, dict[str, Any]] = {
        "a": {"status": "needs_review", "study_date": date(2026, 1, 1), "laboratory": "Zonal"},
        "b": {"status": "confirmed", "study_date": date(2024, 1, 1), "laboratory": "Cordoba"},
        "c": {"status": "confirmed", "study_date": date(2025, 1, 1), "laboratory": "CÓRDOBA"},
        "d": {"status": "draft"},
    }
    names = {}
    for minutes, (name, values) in enumerate(rows.items()):
        confirmed_at = now if values["status"] == "confirmed" else None
        record = await make_record(
            db_session,
            user,
            created_at=now + timedelta(minutes=minutes),
            confirmed_at=confirmed_at,
            **values,
        )
        names[str(record.id)] = name
        if name in "ab":
            await make_result(db_session, record, value_numeric=Decimal(300), ref_high=Decimal(200))

    body = (await client.get(f"/v1/records?{query}")).json()

    assert "".join(names[item["id"]] for item in body["items"]) == expected


async def test_deleted_list_sorted(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    now = datetime.now(UTC)
    first = await make_record(db_session, user, deleted_at=now - timedelta(days=1))
    last = await make_record(db_session, user, deleted_at=now)

    body = (await client.get("/v1/records?deleted=true&sort=deleted_at")).json()

    assert [item["id"] for item in body["items"]] == [str(last.id), str(first.id)]


@pytest.mark.parametrize(
    "query", ["page=0", "page_size=0", "page_size=101", "sort=notes", "order=up"]
)
async def test_list_invalid_page(client: AsyncClient, user: User, query: str) -> None:  # noqa: F811
    assert_error(await client.get(f"/v1/records?{query}"), 422, "validation_error")


async def test_similar_record(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    user: User,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    same = {"study_date": date(2026, 6, 10), "laboratory": "LABORATORIO INVENTADO"}
    await make_record(db_session, await make_user(db_session), **same)
    await make_record(db_session, user, deleted_at=datetime.now(UTC), **same)
    await make_record(db_session, user, study_date=date(2026, 6, 11), laboratory="x")
    assert (await put(client, record, review())).json()["similar_record"] is None

    similar = await make_record(db_session, user, **same)

    body = (await client.get(f"/v1/records/{record.id}")).json()
    assert body["similar_record"] == {
        "id": str(similar.id),
        "study_date": "2026-06-10",
        "laboratory": "LABORATORIO INVENTADO",
    }


# --- Eliminar y recuperar ---------------------------------------------------------


@pytest.mark.parametrize("status", ["draft", "needs_review", "failed"])
async def test_archive_and_restore(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
    db_session: AsyncSession,
    status: str,
) -> None:
    record.status = status
    path = f"/v1/records/{record.id}"

    assert (await client.post(f"{path}/archive")).status_code == 204

    await db_session.refresh(record)
    assert record.deleted_at is not None
    assert_error(await client.get(path), 404, "record_not_found")
    assert_error(await client.post(f"{path}/archive"), 404, "record_not_found")

    restored = await client.post(f"{path}/restore")

    assert (restored.status_code, restored.json()["status"]) == (200, status)
    assert (await client.get(path)).status_code == 200
    assert_error(await client.post(f"{path}/restore"), 409, "invalid_record_status")


async def test_archive_while_processing(
    client: AsyncClient,  # noqa: F811
    record: MedicalRecord,
) -> None:
    record.status = "processing"

    response = await client.post(f"/v1/records/{record.id}/archive")

    assert_error(response, 409, "invalid_record_status")


ROUTES = [("PUT", ""), ("POST", "/archive"), ("POST", "/restore")]


@pytest.mark.parametrize(("method", "suffix"), ROUTES)
@pytest.mark.parametrize("deleted", [False, True])
async def test_other_users_record(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    db_session: AsyncSession,
    method: str,
    suffix: str,
    deleted: bool,
) -> None:
    stranger = await make_user(db_session)
    record = await make_record(
        db_session, stranger, deleted_at=datetime.now(UTC) if deleted else None
    )

    response = await client.request(method, f"/v1/records/{record.id}{suffix}", json=review())

    assert_error(response, 404, "record_not_found")


ALL_ROUTES = [
    ("GET", "/v1/records"),
    ("GET", "/v1/biomarkers"),
    ("POST", "/v1/biomarkers"),
    *[(method, f"/v1/records/{uuid.uuid4()}{suffix}") for method, suffix in ROUTES],
]


@pytest.mark.parametrize(("method", "path"), ALL_ROUTES)
async def test_requires_login(client: AsyncClient, method: str, path: str) -> None:  # noqa: F811
    response = await client.request(method, path, headers=await csrf(client), json=review())

    assert_error(response, 401, "not_authenticated")


@pytest.mark.parametrize(("method", "path"), [route for route in ALL_ROUTES if route[0] != "GET"])
async def test_requires_csrf(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    method: str,
    path: str,
) -> None:
    del client.headers["X-CSRF-Token"]

    assert_error(await client.request(method, path, json=review()), 403, "csrf_failed")


# --- Catálogo ---------------------------------------------------------------------


async def test_create_and_list_biomarkers(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
) -> None:
    data = {"name": " TSH ", "section": "clinical_chemistry", "canonical_unit": "µUI/mL"}

    response = await client.post("/v1/biomarkers", json=data)

    assert response.status_code == 201, response.text
    created = response.json()
    assert created == {
        "id": created["id"],
        "code": None,
        "name": "TSH",
        "section": "clinical_chemistry",
        "canonical_unit": "µUI/mL",
        "is_own": True,
    }
    listed = (await client.get("/v1/biomarkers")).json()
    assert len(listed) == 76  # 75 del catálogo general y el propio
    chemistry = [item for item in listed if item["section"] == "clinical_chemistry"]
    assert listed[: len(chemistry)] == chemistry
    assert (chemistry[0]["code"], chemistry[-1]) == ("glucose", created)
    # Queda reconocido para los próximos informes.
    assert await find(catalog, user, "T.S.H.") == uuid.UUID(created["id"])

    login_as(client, await make_user(catalog))
    assert len((await client.get("/v1/biomarkers")).json()) == 75
    assert (await client.post("/v1/biomarkers", json=data)).status_code == 201


async def test_biomarker_exists(
    client: AsyncClient,  # noqa: F811
    user: User,  # noqa: F811
    catalog: AsyncSession,  # noqa: F811
) -> None:
    data = {"name": "TSH", "section": "clinical_chemistry", "canonical_unit": ""}
    assert (await client.post("/v1/biomarkers", json=data)).status_code == 201

    for name in ("tsh", "Glucosa", "GLUCEMIA", "Neutrófilos (%)"):
        response = await client.post("/v1/biomarkers", json={**data, "name": name})
        assert_error(response, 409, "biomarker_exists")


@pytest.mark.parametrize(
    "change",
    [
        {"name": ""},
        {"name": "***"},
        {"name": "a" * 101},
        {"name": "½" * 60},
        {"name": "T\x00SH"},
        {"section": "urine"},
        {"canonical_unit": "u" * 31},
        {"canonical_unit": "\x00"},
        {"canonical_unit": "½" * 20},
    ],
)
async def test_invalid_biomarker(client: AsyncClient, user: User, change: dict[str, str]) -> None:  # noqa: F811
    data = {"name": "TSH", "section": "clinical_chemistry", "canonical_unit": "", **change}

    assert_error(await client.post("/v1/biomarkers", json=data), 422, "validation_error")
