"""Estudios y sus archivos: /v1/records*."""

import io
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from httpx import AsyncClient, Response
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.uploads import MAX_FILE_BYTES, clean_file_name
from app.models import MedicalRecord, RecordAttachment, User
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

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"0" * 100


def make_pdf(text: str | None = "Glucosa 97 mg/dL", password: str | None = None) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    if text is not None:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 200 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    if password is not None:
        writer.encrypt(user_password=password, owner_password="owner", algorithm="AES-256")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.fixture
def client(make_client: ClientFactory, tmp_path: Path) -> AsyncClient:  # noqa: F811
    return make_client(
        SETTINGS.model_copy(update={"local_storage_dir": str(tmp_path), "s3_bucket": None})
    )


@pytest.fixture
async def user(client: AsyncClient, db_session: AsyncSession) -> User:
    user = await make_user(db_session)
    login_as(client, user)
    client.headers.update(await csrf(client))
    return user


async def make_record(db: AsyncSession, user: User, **overrides: Any) -> MedicalRecord:
    record = MedicalRecord(user_id=user.id, **overrides)
    db.add(record)
    await db.flush()
    await db.refresh(record)
    return record


async def upload(
    client: AsyncClient,
    record_id: uuid.UUID,
    content: bytes = JPEG,
    name: str | None = "analisis.jpg",
) -> Response:
    headers = {} if name is None else {"X-File-Name": quote(name)}
    return await client.post(f"/v1/records/{record_id}/files", content=content, headers=headers)


async def stored(db: AsyncSession, file_id: str) -> RecordAttachment:
    attachment = await db.get(RecordAttachment, uuid.UUID(file_id))
    assert attachment is not None
    return attachment


# --- Crear y ver ------------------------------------------------------------------


async def test_create_and_get(client: AsyncClient, user: User, db_session: AsyncSession) -> None:
    response = await client.post("/v1/records")

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "draft"
    assert body["study_date"] is None
    assert body["files"] == []
    record = await db_session.get(MedicalRecord, uuid.UUID(body["id"]))
    assert record is not None and record.user_id == user.id
    assert (await client.get(f"/v1/records/{body['id']}")).json() == body


ROUTES = [
    ("GET", ""),
    ("POST", "/files"),
    ("POST", f"/files/{uuid.uuid4()}/remove"),
    ("GET", f"/files/{uuid.uuid4()}/content"),
]


@pytest.mark.parametrize(("method", "suffix"), ROUTES)
async def test_requires_login(client: AsyncClient, method: str, suffix: str) -> None:
    response = await client.request(
        method, f"/v1/records/{uuid.uuid4()}{suffix}", headers=await csrf(client)
    )

    assert_error(response, 401, "not_authenticated")


@pytest.mark.parametrize("suffix", ["", *[f"/{uuid.uuid4()}{s}" for m, s in ROUTES if m == "POST"]])
async def test_requires_csrf(client: AsyncClient, user: User, suffix: str) -> None:
    del client.headers["X-CSRF-Token"]

    assert_error(await client.post(f"/v1/records{suffix}"), 403, "csrf_failed")


@pytest.mark.parametrize(("method", "suffix"), ROUTES)
@pytest.mark.parametrize("case", ["missing", "other_user", "admin", "deleted"])
async def test_record_not_found(
    client: AsyncClient,
    user: User,
    db_session: AsyncSession,
    method: str,
    suffix: str,
    case: str,
) -> None:
    """El estudio de otra persona responde igual que uno inexistente, también para un admin."""
    record_id = uuid.uuid4()
    if case == "deleted":
        record_id = (await make_record(db_session, user, deleted_at=datetime.now(UTC))).id
    elif case != "missing":
        record_id = (await make_record(db_session, await make_user(db_session))).id
    if case == "admin":
        login_as(client, await make_user(db_session, role="admin"))

    response = await client.request(method, f"/v1/records/{record_id}{suffix}")

    assert_error(response, 404, "record_not_found")


# --- Subir ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "content_type"),
    [
        (make_pdf(), "application/pdf"),
        (JPEG, "image/jpeg"),
        (PNG, "image/png"),
        (WEBP, "image/webp"),
    ],
)
async def test_upload_and_download(
    client: AsyncClient,
    user: User,
    db_session: AsyncSession,
    content: bytes,
    content_type: str,
) -> None:
    record = await make_record(db_session, user)

    response = await upload(client, record.id, content, "Análisis de junio.pdf")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["position"] == 1
    assert body["original_name"] == "Análisis de junio.pdf"
    assert body["content_type"] == content_type
    assert body["size_bytes"] == len(content)
    assert body["duplicate_of"] is None
    assert "storage_key" not in body
    detail = (await client.get(f"/v1/records/{record.id}")).json()
    assert [file["id"] for file in detail["files"]] == [body["id"]]

    download = await client.get(f"/v1/records/{record.id}/files/{body['id']}/content")

    assert download.status_code == 200
    assert download.content == content
    assert download.headers["content-type"] == content_type
    assert quote("Análisis de junio.pdf") in download.headers["content-disposition"]
    assert download.headers["x-frame-options"] == "SAMEORIGIN"
    assert download.headers["content-security-policy"] == "frame-ancestors 'self'"
    assert download.headers["cache-control"] == "no-store"
    assert download.headers["x-content-type-options"] == "nosniff"


async def test_storage_key_has_no_personal_data(
    client: AsyncClient, user: User, db_session: AsyncSession
) -> None:
    record = await make_record(db_session, user)

    body = (await upload(client, record.id, name="Ana Pérez.jpg")).json()

    attachment = await stored(db_session, body["id"])
    assert attachment.storage_key == f"{user.id}/{record.id}/{body['id']}"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (make_pdf("Glucosa 97 mg/dL"), "Glucosa 97 mg/dL"),
        (make_pdf("Urea 34", password=""), "Urea 34"),  # cifrado, pero se abre sin contraseña
        (make_pdf(None), None),  # escaneado: sin texto
        (JPEG, None),
    ],
)
async def test_keeps_pdf_text(
    client: AsyncClient,
    user: User,
    db_session: AsyncSession,
    content: bytes,
    expected: str | None,
) -> None:
    record = await make_record(db_session, user)

    body = (await upload(client, record.id, content)).json()

    assert (await stored(db_session, body["id"])).text_content == expected


@pytest.mark.parametrize("content", [b"", b"hola", b"<html></html>", b"PK\x03\x04docx"])
async def test_unsupported_type(
    client: AsyncClient, user: User, db_session: AsyncSession, content: bytes
) -> None:
    record = await make_record(db_session, user)

    response = await upload(client, record.id, content, "analisis.pdf")

    assert_error(response, 415, "unsupported_file_type")


@pytest.mark.parametrize("content", [b"%PDF-1.7 roto", make_pdf(password="secreta")])
async def test_unreadable_pdf(
    client: AsyncClient, user: User, db_session: AsyncSession, content: bytes
) -> None:
    record = await make_record(db_session, user)

    assert_error(await upload(client, record.id, content), 422, "unreadable_file")


async def test_max_size_is_accepted(
    client: AsyncClient, user: User, db_session: AsyncSession
) -> None:
    record = await make_record(db_session, user)

    response = await upload(client, record.id, JPEG.ljust(MAX_FILE_BYTES, b"0"))

    assert response.status_code == 201


@pytest.mark.parametrize("declared", [True, False])
async def test_too_large(
    client: AsyncClient, user: User, db_session: AsyncSession, declared: bool
) -> None:
    """También se corta si la petición no dice su tamaño."""
    record = await make_record(db_session, user)
    content = JPEG.ljust(MAX_FILE_BYTES + 1, b"0")

    async def chunks() -> Any:
        for start in range(0, len(content), 1024 * 1024):
            yield content[start : start + 1024 * 1024]

    response = await client.post(
        f"/v1/records/{record.id}/files", content=content if declared else chunks()
    )

    assert_error(response, 413, "file_too_large")


async def test_up_to_ten_files(client: AsyncClient, user: User, db_session: AsyncSession) -> None:
    record = await make_record(db_session, user)
    ids = [(await upload(client, record.id, JPEG + bytes([n]))).json()["id"] for n in range(10)]

    assert_error(await upload(client, record.id), 409, "too_many_files")

    # Al quitar uno se libera el lugar, y el nuevo va al final.
    await client.post(f"/v1/records/{record.id}/files/{ids[0]}/remove")
    response = await upload(client, record.id)
    assert response.status_code == 201
    assert response.json()["position"] == 11


@pytest.mark.parametrize("status", ["processing", "needs_review", "confirmed", "failed"])
async def test_files_change_only_in_draft(
    client: AsyncClient, user: User, db_session: AsyncSession, status: str
) -> None:
    record = await make_record(db_session, user)
    file_id = (await upload(client, record.id)).json()["id"]
    record.study_date, record.confirmed_at = date(2026, 6, 10), datetime.now(UTC)
    record.status = status
    await db_session.flush()

    assert_error(await upload(client, record.id), 409, "invalid_record_status")
    response = await client.post(f"/v1/records/{record.id}/files/{file_id}/remove")
    assert_error(response, 409, "invalid_record_status")
    # Verlos se puede siempre.
    response = await client.get(f"/v1/records/{record.id}/files/{file_id}/content")
    assert response.status_code == 200


async def test_storage_unavailable(
    client: AsyncClient, user: User, db_session: AsyncSession, tmp_path: Path
) -> None:
    record = await make_record(db_session, user)
    await db_session.commit()
    record_id = record.id
    (tmp_path / str(user.id)).write_text("un archivo donde tendría que ir la carpeta")

    assert_error(await upload(client, record_id), 503, "storage_unavailable")

    # La sesión de cada petición se descarta al fallar; acá es compartida.
    await db_session.rollback()
    rows = await db_session.scalars(
        select(RecordAttachment).where(RecordAttachment.record_id == record_id)
    )
    assert list(rows) == []


# --- Repetidos --------------------------------------------------------------------


async def test_warns_about_duplicate(
    client: AsyncClient, user: User, db_session: AsyncSession
) -> None:
    first = await make_record(
        db_session, user, study_date=date(2026, 6, 10), laboratory="Laboratorio Sur"
    )
    await upload(client, first.id)
    second = await make_record(db_session, user)

    response = await upload(client, second.id, name="otro-nombre.jpg")

    assert response.status_code == 201
    assert response.json()["duplicate_of"] == {
        "id": str(first.id),
        "study_date": "2026-06-10",
        "laboratory": "Laboratorio Sur",
    }


@pytest.mark.parametrize("case", ["other_user", "deleted_record", "removed_file"])
async def test_not_a_duplicate(
    client: AsyncClient, user: User, db_session: AsyncSession, case: str
) -> None:
    owner = await make_user(db_session) if case == "other_user" else user
    login_as(client, owner)
    first = await make_record(db_session, owner)
    file_id = (await upload(client, first.id)).json()["id"]
    if case == "deleted_record":
        first.deleted_at = datetime.now(UTC)
        await db_session.flush()
    elif case == "removed_file":
        await client.post(f"/v1/records/{first.id}/files/{file_id}/remove")
    login_as(client, user)

    response = await upload(client, (await make_record(db_session, user)).id)

    assert response.json()["duplicate_of"] is None


# --- Quitar y ver archivos --------------------------------------------------------


async def test_remove_is_logical(
    client: AsyncClient, user: User, db_session: AsyncSession, tmp_path: Path
) -> None:
    record = await make_record(db_session, user)
    file_id = (await upload(client, record.id)).json()["id"]

    response = await client.post(f"/v1/records/{record.id}/files/{file_id}/remove")

    assert response.status_code == 204
    assert (await client.get(f"/v1/records/{record.id}")).json()["files"] == []
    attachment = await stored(db_session, file_id)
    assert attachment.deleted_at is not None
    assert (tmp_path / attachment.storage_key).read_bytes() == JPEG
    for method, action in (("GET", "content"), ("POST", "remove")):
        response = await client.request(method, f"/v1/records/{record.id}/files/{file_id}/{action}")
        assert_error(response, 404, "file_not_found")


async def test_file_of_another_record(
    client: AsyncClient, user: User, db_session: AsyncSession
) -> None:
    file_id = (await upload(client, (await make_record(db_session, user)).id)).json()["id"]
    other = await make_record(db_session, user)

    response = await client.get(f"/v1/records/{other.id}/files/{file_id}/content")

    assert_error(response, 404, "file_not_found")


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, "archivo"),
        ("", "archivo"),
        ("an%C3%A1lisis%20junio.pdf", "análisis junio.pdf"),
        ("..%2F..%2Fetc%2Fpasswd", "passwd"),
        ("C%3A%5CUsers%5CAna%5Ca.pdf", "a.pdf"),
        ("a%0D%0Ab%00.pdf", "ab.pdf"),
        ("x" * 300, "x" * 255),
    ],
)
def test_clean_file_name(header: str | None, expected: str) -> None:
    assert clean_file_name(header) == expected
