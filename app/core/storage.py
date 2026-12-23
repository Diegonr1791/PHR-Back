"""Almacenamiento privado de los archivos de los estudios.

En staging es un bucket de Cloudflare R2 (API compatible con S3) y en local, una carpeta. El
navegador nunca llega al almacenamiento: los archivos entran y salen siempre por la API, que
controla de quién son.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import IO, Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import status

from app.core.config import Settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)

CHUNK_SIZE = 64 * 1024


class Storage(Protocol):
    async def put(self, key: str, file: IO[bytes], content_type: str) -> None:
        """Guarda el archivo entero, desde el principio."""

    async def open(self, key: str) -> AsyncIterator[bytes]:
        """Abre el archivo y devuelve sus partes. Si no se puede abrir, falla acá y no después."""


def _unavailable() -> AppError:
    return AppError(status.HTTP_503_SERVICE_UNAVAILABLE, "storage_unavailable")


async def _chunks(file: Any) -> AsyncIterator[bytes]:
    try:
        while chunk := await asyncio.to_thread(file.read, CHUNK_SIZE):
            yield chunk
    finally:
        file.close()


class LocalStorage:
    """Carpeta en disco, solo para desarrollo y tests."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _write(self, key: str, file: IO[bytes]) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        file.seek(0)
        with path.open("wb") as target:
            while chunk := file.read(CHUNK_SIZE):
                target.write(chunk)

    async def put(self, key: str, file: IO[bytes], content_type: str) -> None:
        try:
            await asyncio.to_thread(self._write, key, file)
        except OSError as exc:
            logger.error("local storage put failed: %s", type(exc).__name__)
            raise _unavailable() from exc

    async def open(self, key: str) -> AsyncIterator[bytes]:
        try:
            file = await asyncio.to_thread((self.root / key).open, "rb")
        except OSError as exc:
            logger.error("local storage get failed: %s", type(exc).__name__)
            raise _unavailable() from exc
        return _chunks(file)


class S3Storage:
    """Bucket compatible con S3. boto3 es bloqueante, así que cada llamada corre en un hilo."""

    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    async def _call(self, operation: str, **kwargs: Any) -> Any:
        try:
            return await asyncio.to_thread(
                getattr(self._client, operation), Bucket=self._bucket, **kwargs
            )
        except (BotoCoreError, ClientError) as exc:
            # Solo el tipo y el código: el mensaje de boto3 puede traer la ruta del archivo.
            code = exc.response["Error"].get("Code") if isinstance(exc, ClientError) else None
            logger.error("s3 %s failed: %s %s", operation, type(exc).__name__, code)
            raise _unavailable() from exc

    async def put(self, key: str, file: IO[bytes], content_type: str) -> None:
        file.seek(0)
        await self._call("put_object", Key=key, Body=file, ContentType=content_type)

    async def open(self, key: str) -> AsyncIterator[bytes]:
        response = await self._call("get_object", Key=key)
        return _chunks(response["Body"])


class UnconfiguredStorage:
    """Falta configurar el bucket: la API funciona, pero no se pueden subir ni ver archivos."""

    async def put(self, key: str, file: IO[bytes], content_type: str) -> None:
        raise _unavailable()

    async def open(self, key: str) -> AsyncIterator[bytes]:
        raise _unavailable()


@lru_cache
def _s3_storage(endpoint_url: str, bucket: str, access_key: str, secret_key: str) -> S3Storage:
    client = boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="auto",
        config=Config(
            connect_timeout=5,
            read_timeout=30,
            retries={"max_attempts": 3, "mode": "standard"},
            # Checksums de S3 que no todos los servicios compatibles aceptan.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    return S3Storage(client, bucket)


def get_storage(settings: Settings) -> Storage:
    if (
        settings.s3_endpoint_url
        and settings.s3_bucket
        and settings.s3_access_key_id
        and settings.s3_secret_access_key
    ):
        return _s3_storage(
            settings.s3_endpoint_url,
            settings.s3_bucket,
            settings.s3_access_key_id,
            settings.s3_secret_access_key,
        )
    if settings.is_local:
        return LocalStorage(Path(settings.local_storage_dir))
    return UnconfiguredStorage()
