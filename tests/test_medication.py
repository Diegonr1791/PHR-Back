"""Medicación por visita médica: /v1/medication*."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MedicationItem, MedicationVisit, User
from tests.test_auth import (  # noqa: F401  (make_client y _reset_rate_limit son fixtures)
    SETTINGS,
    ClientFactory,
    _reset_rate_limit,
    assert_error,
    csrf,
    login_as,
    make_client,
    make_user,
)

URL = "/v1/medication"


@pytest.fixture
def client(make_client: ClientFactory) -> AsyncClient:  # noqa: F811
    return make_client(SETTINGS)


@pytest.fixture
async def user(client: AsyncClient, db_session: AsyncSession) -> User:
    user = await make_user(db_session)
    login_as(client, user)
    client.headers.update(await csrf(client))
    return user


def med(name: str, dose: str, instructions: str | None = None) -> dict[str, Any]:
    return {"name": name, "dose": dose, "instructions": instructions}


async def add_visit(
    client: AsyncClient, visit_date: str, *medications: dict[str, Any], **extra: Any
) -> dict[str, Any]:
    response = await client.post(
        f"{URL}/visits",
        json={"visit_date": visit_date, "medications": list(medications), **extra},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def overview(client: AsyncClient) -> dict[str, Any]:
    response = await client.get(URL)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def changes(body: dict[str, Any]) -> dict[str, list[tuple[str | None, str | None] | None]]:
    return {
        row["name"]: [cell and (cell["dose"], cell["change"]) for cell in row["cells"]]
        for row in body["history"]
    }


# --- Acceso -----------------------------------------------------------------------

VISIT_ROUTES = [("GET", ""), ("PUT", ""), ("POST", "/archive"), ("POST", "/restore")]
BODY = {"visit_date": "2026-01-10", "medications": [], "revision": 0}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ""),
        ("GET", "/visits"),
        ("POST", "/visits"),
        *[(method, f"/visits/{uuid.uuid4()}{suffix}") for method, suffix in VISIT_ROUTES],
    ],
)
async def test_requires_login(client: AsyncClient, method: str, path: str) -> None:
    response = await client.request(method, URL + path, json=BODY, headers=await csrf(client))

    assert_error(response, 401, "not_authenticated")


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/visits"),
        *[
            (method, f"/visits/{uuid.uuid4()}{suffix}")
            for method, suffix in VISIT_ROUTES
            if method != "GET"
        ],
    ],
)
async def test_requires_csrf(client: AsyncClient, user: User, method: str, path: str) -> None:
    del client.headers["X-CSRF-Token"]

    assert_error(await client.request(method, URL + path, json=BODY), 403, "csrf_failed")


@pytest.mark.parametrize(
    ("method", "suffix", "case"),
    [
        (method, suffix, case)
        for method, suffix in VISIT_ROUTES
        for case in ("missing", "other_user", "admin", "deleted")
        # Una eliminada sí se puede recuperar.
        if (suffix, case) != ("/restore", "deleted")
    ],
)
async def test_visit_not_found(
    client: AsyncClient, user: User, db_session: AsyncSession, method: str, suffix: str, case: str
) -> None:
    """La visita de otra persona responde igual que una inexistente, también para un admin."""
    visit_id = str(uuid.uuid4())
    if case != "missing":
        visit_id = (await add_visit(client, "2026-01-10", med("Losartán", "50 mg")))["id"]
    if case == "deleted":
        await client.post(f"{URL}/visits/{visit_id}/archive")
    elif case != "missing":
        role = "admin" if case == "admin" else "user"
        login_as(client, await make_user(db_session, role=role))

    response = await client.request(method, f"{URL}/visits/{visit_id}{suffix}", json=BODY)

    assert_error(response, 404, "visit_not_found")


async def test_other_users_data_is_not_listed(
    client: AsyncClient, user: User, db_session: AsyncSession
) -> None:
    await add_visit(client, "2026-01-10", med("Losartán", "50 mg"))
    login_as(client, await make_user(db_session))

    assert await overview(client) == {"current": [], "visits": [], "history": []}
    assert (await client.get(f"{URL}/visits")).json()["total"] == 0


# --- Cargar y corregir ------------------------------------------------------------


async def test_create_and_get(client: AsyncClient, user: User) -> None:
    body = await add_visit(
        client,
        "2026-01-10",
        med(" Losartán ", "50 mg", "1 a la mañana"),
        med("Metformina", "850 mg", " "),
        doctor="Dra. Ruiz",
        notes="",
    )

    assert body["visit_date"] == "2026-01-10"
    assert body["doctor"] == "Dra. Ruiz"
    assert body["notes"] is None
    assert body["revision"] == 0
    assert body["medications"] == [
        med("Losartán", "50 mg", "1 a la mañana"),
        med("Metformina", "850 mg"),
    ]
    assert (await client.get(f"{URL}/visits/{body['id']}")).json() == body


async def test_visit_without_medications(client: AsyncClient, user: User) -> None:
    """El médico puede suspender todo."""
    await add_visit(client, "2026-01-10", med("Losartán", "50 mg"))
    await add_visit(client, "2026-02-10")

    body = await overview(client)

    assert body["current"] == []
    assert changes(body) == {"Losartán": [("50 mg", "started"), (None, "stopped")]}


@pytest.mark.parametrize("method", ["POST", "PUT"])
async def test_date_in_future(client: AsyncClient, user: User, method: str) -> None:
    visit = await add_visit(client, "2026-01-10")
    url = f"{URL}/visits" + (f"/{visit['id']}" if method == "PUT" else "")
    tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()

    response = await client.request(method, url, json={**BODY, "visit_date": tomorrow})

    assert_error(response, 422, "visit_date_in_future")


@pytest.mark.parametrize("method", ["POST", "PUT"])
async def test_duplicate_medication(client: AsyncClient, user: User, method: str) -> None:
    visit = await add_visit(client, "2026-01-10")
    url = f"{URL}/visits" + (f"/{visit['id']}" if method == "PUT" else "")
    medications = [med("Losartán", "50 mg"), med("LOSARTAN", "100 mg")]

    response = await client.request(method, url, json={**BODY, "medications": medications})

    assert_error(response, 422, "duplicate_medication")


@pytest.mark.parametrize(
    "change",
    [
        {"visit_date": None},
        {"visit_date": "ayer"},
        {"doctor": "x" * 256},
        {"notes": "nota\x00"},
        {"medications": [med("", "50 mg")]},
        {"medications": [med("Losartán", "  ")]},
        {"medications": [med("Losartán", "50 mg", "x" * 501)]},
        {"medications": [med(f"Droga {n}", "1 mg") for n in range(101)]},
    ],
)
async def test_invalid_data(client: AsyncClient, user: User, change: dict[str, Any]) -> None:
    response = await client.post(f"{URL}/visits", json={**BODY, **change})

    assert_error(response, 422, "validation_error")


async def test_update(client: AsyncClient, user: User, db_session: AsyncSession) -> None:
    """Corregir reemplaza la lista, y lo que se quitó queda como baja lógica."""
    visit = await add_visit(
        client, "2026-01-10", med("Losartán", "50 mg"), med("Omeprazol", "20 mg")
    )

    response = await client.put(
        f"{URL}/visits/{visit['id']}",
        json={
            "visit_date": "2026-01-12",
            "doctor": "Dr. Sosa",
            "notes": "Control en un mes",
            "medications": [med("Metformina", "500 mg"), med("losartan", "100 mg")],
            "revision": visit["revision"],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["visit_date"], body["doctor"], body["revision"]) == ("2026-01-12", "Dr. Sosa", 1)
    assert body["notes"] == "Control en un mes"
    assert body["medications"] == [med("Metformina", "500 mg"), med("losartan", "100 mg")]
    items = (
        await db_session.scalars(
            select(MedicationItem).where(MedicationItem.visit_id == uuid.UUID(visit["id"]))
        )
    ).all()
    assert {item.name: item.deleted_at is not None for item in items} == {
        "Metformina": False,
        "losartan": False,
        "Omeprazol": True,
    }


async def test_update_with_old_revision(client: AsyncClient, user: User) -> None:
    visit = await add_visit(client, "2026-01-10")
    url = f"{URL}/visits/{visit['id']}"
    assert (await client.put(url, json=BODY)).status_code == 200

    assert_error(await client.put(url, json=BODY), 409, "visit_changed")


# --- Eliminar y recuperar ---------------------------------------------------------


async def test_archive_and_restore(
    client: AsyncClient, user: User, db_session: AsyncSession
) -> None:
    first = await add_visit(client, "2026-01-10", med("Losartán", "50 mg"))
    second = await add_visit(client, "2026-02-10", med("Losartán", "100 mg"))

    response = await client.post(f"{URL}/visits/{second['id']}/archive")

    assert response.status_code == 204
    assert (await overview(client))["current"][0]["dose"] == "50 mg"
    assert await db_session.get(MedicationVisit, uuid.UUID(second["id"])) is not None
    active = (await client.get(f"{URL}/visits")).json()
    deleted = (await client.get(f"{URL}/visits", params={"deleted": True})).json()
    assert [row["id"] for row in active["items"]] == [first["id"]]
    assert [row["id"] for row in deleted["items"]] == [second["id"]]
    assert deleted["items"][0]["deleted_at"] is not None

    restored = await client.post(f"{URL}/visits/{second['id']}/restore")

    assert restored.status_code == 200
    assert restored.json()["medications"] == second["medications"]
    assert (await overview(client))["current"][0]["dose"] == "100 mg"


async def test_restore_active_visit(client: AsyncClient, user: User) -> None:
    visit = await add_visit(client, "2026-01-10")

    response = await client.post(f"{URL}/visits/{visit['id']}/restore")

    assert_error(response, 409, "visit_not_deleted")


async def test_list_is_paginated(client: AsyncClient, user: User) -> None:
    for day in ("2026-02-10", "2026-03-10", "2026-01-10"):
        await add_visit(client, day, med("Losartán", "50 mg"), med("Omeprazol", "20 mg"))

    first = (await client.get(f"{URL}/visits", params={"page_size": 2})).json()
    second = (await client.get(f"{URL}/visits", params={"page_size": 2, "page": 2})).json()

    assert [row["visit_date"] for row in first["items"]] == ["2026-03-10", "2026-02-10"]
    assert [row["visit_date"] for row in second["items"]] == ["2026-01-10"]
    assert (first["total"], second["total"]) == (3, 3)
    assert first["items"][0]["medication_count"] == 2


# --- Medicación actual e historial ------------------------------------------------


async def test_overview(client: AsyncClient, user: User) -> None:
    """Se cargan desordenadas: vale la fecha de la visita, no la de carga."""
    await add_visit(
        client,
        "2026-06-02",
        med("Losartan", "50 mg", "1 a la mañana"),
        med("Levotiroxina", "50 mcg"),
        med("Metformina", "media pastilla"),
        doctor="Dra. Ruiz",
    )
    await add_visit(
        client,
        "2025-03-12",
        med("Losartán", "25 mg", "1 a la mañana"),
        med("Levotiroxina", "75 mcg"),
        med("Omeprazol", "20 mg"),
    )
    await add_visit(
        client,
        "2026-09-15",
        med("Levotiroxina", "50 mcg"),
        med("Losartán", "50 mg", "1 a la noche"),
        med("Metformina", "1 pastilla"),
    )

    body = await overview(client)

    assert [visit["visit_date"] for visit in body["visits"]] == [
        "2025-03-12",
        "2026-06-02",
        "2026-09-15",
    ]
    assert body["visits"][1]["doctor"] == "Dra. Ruiz"
    assert body["current"] == [
        {**med("Levotiroxina", "50 mcg"), "since": "2026-06-02"},
        {**med("Losartán", "50 mg", "1 a la noche"), "since": "2026-06-02"},
        {**med("Metformina", "1 pastilla"), "since": "2026-09-15"},
    ]
    assert changes(body) == {
        "Levotiroxina": [("75 mcg", "started"), ("50 mcg", "decreased"), ("50 mcg", None)],
        "Losartán": [
            ("25 mg", "started"),
            ("50 mg", "increased"),
            ("50 mg", "instructions_changed"),
        ],
        "Metformina": [None, ("media pastilla", "started"), ("1 pastilla", "changed")],
        "Omeprazol": [("20 mg", "started"), (None, "stopped"), None],
    }
    assert list(changes(body)) == ["Levotiroxina", "Losartán", "Metformina", "Omeprazol"]


async def test_medication_that_comes_back(client: AsyncClient, user: User) -> None:
    """Si se suspendió y vuelve, la fecha es la de la vuelta aunque la dosis sea la misma."""
    await add_visit(client, "2026-01-10", med("Omeprazol", "20 mg"))
    await add_visit(client, "2026-02-10")
    await add_visit(client, "2026-03-10", med("Omeprazol", "20 mg"))

    body = await overview(client)

    assert body["current"][0]["since"] == "2026-03-10"
    assert changes(body) == {
        "Omeprazol": [("20 mg", "started"), (None, "stopped"), ("20 mg", "started")]
    }


async def test_two_visits_on_the_same_day(
    client: AsyncClient, user: User, db_session: AsyncSession
) -> None:
    """La actual es la última que se cargó, y las dos quedan en el historial."""
    first = await add_visit(client, "2026-01-10", med("Losartán", "50 mg"))
    second = await add_visit(client, "2026-01-10", med("Losartán", "100 mg"))
    # En los tests todo comparte transacción, y por eso también la hora de carga.
    saved = await db_session.get(MedicationVisit, uuid.UUID(first["id"]))
    assert saved is not None
    saved.created_at -= timedelta(hours=1)
    await db_session.flush()

    body = await overview(client)

    assert [visit["id"] for visit in body["visits"]] == [first["id"], second["id"]]
    assert body["current"][0]["dose"] == "100 mg"
    assert changes(body) == {"Losartán": [("50 mg", "started"), ("100 mg", "increased")]}
