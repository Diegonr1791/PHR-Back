"""Password hashing (bcrypt) and strength policy."""

import re

import bcrypt

MIN_LENGTH = 10
# bcrypt only uses the first 72 bytes; longer inputs are rejected instead of silently truncated.
MAX_BYTES = 72

_HAS_LETTER = re.compile(r"[^\W\d_]")
_HAS_DIGIT = re.compile(r"\d")


class WeakPasswordError(ValueError):
    """The password does not meet the policy (API code: `weak_password`)."""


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
        # Malformed hash or a password over 72 bytes: never a match.
        return False
