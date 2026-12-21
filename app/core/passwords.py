"""Hash de contraseñas (bcrypt) y política de seguridad."""

import re

import bcrypt

MIN_LENGTH = 10
# bcrypt solo usa los primeros 72 bytes; las más largas se rechazan en vez de truncarse en silencio.
MAX_BYTES = 72

_HAS_LETTER = re.compile(r"[^\W\d_]")
_HAS_DIGIT = re.compile(r"\d")


class WeakPasswordError(ValueError):
    """La contraseña no cumple la política (código de la API: `weak_password`)."""


def validate_password_strength(password: str) -> None:
    if len(password) < MIN_LENGTH:
        raise WeakPasswordError(f"must have at least {MIN_LENGTH} characters")
    if len(password.encode()) > MAX_BYTES:
        raise WeakPasswordError(f"must have at most {MAX_BYTES} bytes")
    if not _HAS_LETTER.search(password) or not _HAS_DIGIT.search(password):
        raise WeakPasswordError("must contain at least one letter and one digit")


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        # Hash mal formado o contraseña de más de 72 bytes: nunca coincide.
        return False
