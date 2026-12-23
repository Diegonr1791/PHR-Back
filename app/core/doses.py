"""Compara dosis escritas como texto libre ("50 mg", "0,5 mg", "media pastilla").

Solo dice si una dosis subió o bajó cuando las dos tienen un número y una unidad comparables.
Ante la duda responde que cambió, sin decir hacia dónde.
"""

import re
from decimal import Decimal
from typing import Literal

from app.core.lab_text import normalize_name, normalize_unit
from app.core.lab_values import parse_number

DoseChange = Literal["increased", "decreased", "changed"]

_DOSE_RE = re.compile(r"(\d+(?:[.,]\d+)*)\s*([^\d\s][^\d]*)")
# Todo a microgramos. Las demás unidades (UI, gotas, mL) solo se comparan consigo mismas.
_MASS = {"mcg": Decimal(1), "ug": Decimal(1), "mg": Decimal(1000), "g": Decimal(1_000_000)}


def medication_key(name: str) -> str:
    """El mismo medicamento aunque cambien las mayúsculas, los acentos o la puntuación."""
    return normalize_name(name) or name.casefold()


def same_text(first: str | None, second: str | None) -> bool:
    return _plain(first) == _plain(second)


def compare_doses(before: str, after: str) -> DoseChange | None:
    """None si es la misma dosis, también si está escrita de otra forma ("1 g" y "1000 mg")."""
    if same_text(before, after):
        return None
    old, new = _amount(before), _amount(after)
    if old is None or new is None or old[1] != new[1]:
        return "changed"
    if old[0] == new[0]:
        return None
    return "increased" if new[0] > old[0] else "decreased"


def _plain(text: str | None) -> str:
    return " ".join((text or "").casefold().split())


def _amount(dose: str) -> tuple[Decimal, str] | None:
    match = _DOSE_RE.fullmatch(dose.strip())
    if match is None:
        return None
    number = parse_number(match[1], None)
    if number.value is None or number.ambiguous:  # "1.500" puede ser mil quinientos o uno y medio
        return None
    unit = normalize_unit(match[2])
    if unit in _MASS:
        return number.value * _MASS[unit], "mcg"
    return number.value, unit
