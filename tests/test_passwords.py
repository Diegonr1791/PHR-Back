import pytest

from app.core.passwords import (
    WeakPasswordError,
    hash_password,
    validate_password_strength,
    verify_password,
)


def test_hash_and_verify() -> None:
    hashed = hash_password("clave-segura-123")

    assert hashed != "clave-segura-123"
    assert hashed.startswith("$2b$")
    assert verify_password("clave-segura-123", hashed)
    assert not verify_password("otra-clave-123", hashed)


def test_each_hash_uses_its_own_salt() -> None:
    assert hash_password("clave-segura-123") != hash_password("clave-segura-123")


def test_verify_never_raises_on_bad_input() -> None:
    assert not verify_password("x" * 100, hash_password("clave-segura-123"))
    assert not verify_password("clave-segura-123", "not-a-hash")


@pytest.mark.parametrize("password", ["clave12345", "ContraseñaLarga9", "a1" * 30])
def test_strong_passwords_pass(password: str) -> None:
    validate_password_strength(password)


@pytest.mark.parametrize(
    "password",
    [
        "corta1",  # demasiado corta
        "sololetrasaqui",  # sin número
        "1234567890",  # sin letra
        "a1" * 37,  # más de 72 bytes
        "ñ1" * 25,  # 50 caracteres pero 75 bytes
    ],
)
def test_weak_passwords_fail(password: str) -> None:
    with pytest.raises(WeakPasswordError):
        validate_password_strength(password)
