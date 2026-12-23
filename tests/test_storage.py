"""Almacenamiento: carpeta local, bucket S3 (con respuestas simuladas) y sin configurar."""

import io
import logging
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from app.core.config import Settings
from app.core.errors import AppError
from app.core.storage import LocalStorage, S3Storage, Storage, UnconfiguredStorage, get_storage

KEY = "user/record/file"
S3_SETTINGS = {
    "s3_endpoint_url": "https://example.r2.cloudflarestorage.com",
    "s3_bucket": "bucket",
    "s3_access_key_id": "test-id",
    "s3_secret_access_key": "test-value",
}
OUTSIDE_LOCAL = {"environment": "staging", "proxy_secret": "s" * 32, "jwt_secret": "s" * 32}


def settings(**overrides: Any) -> Settings:
    empty = dict.fromkeys(S3_SETTINGS)
    return Settings(**{**empty, **overrides})


async def read(storage: Storage, key: str = KEY) -> bytes:
    return b"".join([chunk async for chunk in await storage.open(key)])


@pytest.fixture
def s3() -> tuple[S3Storage, Stubber]:
    client = boto3.client(
        "s3", region_name="auto", aws_access_key_id="test-id", aws_secret_access_key="test-value"
    )
    return S3Storage(client, "bucket"), Stubber(client)


async def test_local_round_trip(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    content = b"x" * 200_000
    file = io.BytesIO(content)
    file.read()  # aunque quede leído hasta el final, se guarda entero

    await storage.put(KEY, file, "application/pdf")

    assert await read(storage) == content


async def test_local_missing_file(tmp_path: Path) -> None:
    with pytest.raises(AppError, match="storage_unavailable"):
        await LocalStorage(tmp_path).open(KEY)


async def test_s3_put(s3: tuple[S3Storage, Stubber]) -> None:
    storage, stubber = s3
    file = io.BytesIO(b"content")
    stubber.add_response(
        "put_object",
        {},
        {"Bucket": "bucket", "Key": KEY, "Body": file, "ContentType": "application/pdf"},
    )

    with stubber:
        await storage.put(KEY, file, "application/pdf")

    stubber.assert_no_pending_responses()


async def test_s3_open(s3: tuple[S3Storage, Stubber]) -> None:
    storage, stubber = s3
    body = StreamingBody(io.BytesIO(b"content"), 7)
    stubber.add_response("get_object", {"Body": body}, {"Bucket": "bucket", "Key": KEY})

    with stubber:
        assert await read(storage) == b"content"


async def test_s3_error_does_not_log_the_key(
    s3: tuple[S3Storage, Stubber], caplog: pytest.LogCaptureFixture
) -> None:
    storage, stubber = s3
    stubber.add_client_error("get_object", "NoSuchKey", f"{KEY} does not exist")

    with stubber, caplog.at_level(logging.ERROR), pytest.raises(AppError) as error:
        await storage.open(KEY)

    assert (error.value.status_code, error.value.code) == (503, "storage_unavailable")
    assert "NoSuchKey" in caplog.text
    assert KEY not in caplog.text


def test_choice_by_settings() -> None:
    assert isinstance(get_storage(settings()), LocalStorage)
    assert isinstance(get_storage(settings(**S3_SETTINGS)), S3Storage)
    assert isinstance(get_storage(settings(**OUTSIDE_LOCAL, **S3_SETTINGS)), S3Storage)


@pytest.mark.parametrize("missing", sorted(S3_SETTINGS))
async def test_incomplete_settings_outside_local(missing: str) -> None:
    """Falta un dato: la API arranca igual, pero los archivos no están disponibles."""
    storage = get_storage(settings(**OUTSIDE_LOCAL, **{**S3_SETTINGS, missing: ""}))

    assert isinstance(storage, UnconfiguredStorage)
    with pytest.raises(AppError, match="storage_unavailable"):
        await storage.put(KEY, io.BytesIO(b"x"), "application/pdf")
    with pytest.raises(AppError, match="storage_unavailable"):
        await storage.open(KEY)
