"""Validadores de texto compartidos por los schemas."""


def no_null_character(value: str) -> str:
    """Postgres no guarda el carácter nulo: se rechaza acá y no como un error interno."""
    if "\x00" in value:
        raise ValueError("null character")
    return value


def empty_to_none(value: str | None) -> str | None:
    return value or None
