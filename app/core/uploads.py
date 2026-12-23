"""Control de los archivos que sube el usuario: tamaño, tipo real y lectura del PDF."""

import hashlib
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import IO
from urllib.parse import unquote

from fastapi import status
from pypdf import PdfReader

from app.core.errors import AppError

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 20 * 1024 * 1024
# Un informe tiene pocas páginas. El tope evita que un PDF enorme ocupe el servidor.
MAX_TEXT_PAGES = 50
MAX_NAME_LENGTH = 255


@dataclass(frozen=True)
class InspectedFile:
    content_type: str
    size_bytes: int
    sha256: str
    text_content: str | None


async def receive(stream: AsyncIterator[bytes], target: IO[bytes]) -> None:
    """Copia el cuerpo de la petición a `target` y corta apenas supera el máximo."""
    size = 0
    async for chunk in stream:
        size += len(chunk)
        if size > MAX_FILE_BYTES:
            raise AppError(status.HTTP_413_CONTENT_TOO_LARGE, "file_too_large")
        target.write(chunk)


def clean_file_name(header: str | None) -> str:
    """Nombre original, sin carpetas ni caracteres de control."""
    name = unquote(header or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    return name[:MAX_NAME_LENGTH] or "archivo"


def detect_content_type(head: bytes) -> str | None:
    """Tipo según el contenido. El nombre y el `Content-Type` los elige quien sube el archivo."""
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def _pdf_text(file: IO[bytes]) -> str | None:
    """Texto del PDF, o None si no tiene (escaneado). Falla si está dañado o pide contraseña."""
    file.seek(0)
    try:
        reader = PdfReader(file)
        # Muchos PDF están cifrados sin contraseña de apertura: esos se leen igual.
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("password required")
        if len(reader.pages) == 0:
            raise ValueError("no pages")
    except Exception as exc:  # pypdf lanza errores muy variados con archivos dañados
        raise AppError(status.HTTP_422_UNPROCESSABLE_CONTENT, "unreadable_file") from exc

    try:
        pages = [page.extract_text() for page in reader.pages[:MAX_TEXT_PAGES]]
    except Exception as exc:
        # El archivo abre pero su texto no se puede extraer: se trata como un escaneado.
        logger.warning("pdf text extraction failed: %s", type(exc).__name__)
        return None
    # Postgres no acepta el carácter nulo ni surrogates sueltos en un texto.
    text = "\n".join(pages).replace("\x00", "").encode("utf-8", "ignore").decode()
    return text.strip() or None


def inspect(file: IO[bytes]) -> InspectedFile:
    """Es bloqueante: se llama en un hilo aparte."""
    file.seek(0)
    content_type = detect_content_type(file.read(16))
    if content_type is None:
        raise AppError(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "unsupported_file_type")
    file.seek(0)
    digest = hashlib.sha256()
    size = 0
    while chunk := file.read(64 * 1024):
        digest.update(chunk)
        size += len(chunk)
    return InspectedFile(
        content_type=content_type,
        size_bytes=size,
        sha256=digest.hexdigest(),
        text_content=_pdf_text(file) if content_type == "application/pdf" else None,
    )
