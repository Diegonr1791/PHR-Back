"""Convierte en números lo impreso en un informe: resultados y valores de referencia.

La IA solo transcribe. Interpretar "1.280" es trabajo de este módulo, que se puede probar: el
punto es decimal en unos informes y separador de miles en otros, y eso se decide mirando todos
los números del informe.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from app.core.lab_text import normalize_name

_NUMBER = r"\d+(?:[.,]\d+)*"
_NUMBER_RE = re.compile(_NUMBER)
# Marcas que algunos laboratorios agregan a un valor fuera de referencia.
_FLAG = r"(?:\*+|[↑↓]|\b[HLAB]\b)"
_VALUE_RE = re.compile(rf"(?:{_FLAG}\s*)*([+-]?{_NUMBER})\s*%?\s*(?:\(?{_FLAG}\)?\s*)*")
_RANGE_RE = re.compile(
    rf"(?<![\d.,])({_NUMBER})\s*(?:-|a|hasta|y)\s*({_NUMBER})(?![\d.,]*\d)", re.IGNORECASE
)
_UPPER_RE = re.compile(
    rf"(?:<=?|≤|\b(?:hasta|menor(?:es)?(?: o igual)?(?: (?:de|a|que))?|inferior a|máx(?:imo)?\.?))"
    rf"\s*({_NUMBER})",
    re.IGNORECASE,
)
_LOWER_RE = re.compile(
    rf"(?:>=?|≥|\b(?:desde|mayor(?:es)?(?: o igual)?(?: (?:de|a|que))?|superior a|mín(?:imo)?\.?))"
    rf"\s*({_NUMBER})",
    re.IGNORECASE,
)
# "Mayor a 19 años", "18 a 60 años": dice para quién es la referencia, no es parte del rango.
_AGE_RE = re.compile(
    rf"(?:(?:>=?|<=?|≥|≤|\b(?:de|desde|hasta|entre|mayor(?:es)?|menor(?:es)?|o igual|a|que))\s*)*"
    rf"(?<![\d.,]){_NUMBER}(?:\s*(?:-|a|y|hasta)\s*{_NUMBER})?\s*(?:años?|mes(?:es)?|días?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedNumber:
    value: Decimal | None
    # El mismo texto admite dos lecturas (1.234) y el informe no alcanza para decidir.
    ambiguous: bool = False


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub("[−–—]", "-", text)).strip()  # noqa: RUF001


def _decimal_mark_of(token: str) -> str | None:
    """Separador decimal que delata un número, o None si no dice nada (1234 o 1.234)."""
    marks = [char for char in token if char in ".,"]
    if not marks:
        return None
    if len(set(marks)) == 2:  # 1.234,5: el último es el decimal
        return marks[-1]
    other = "," if marks[0] == "." else "."
    if len(marks) > 1:  # 4.850.000: el que se repite separa miles
        return other
    whole, decimals = re.split(r"[.,]", token)
    # 1,28 y 0.950 solo pueden ser decimales; 1.234 puede ser las dos cosas.
    return marks[0] if len(decimals) != 3 or len(whole) > 3 or whole.startswith("0") else None


def detect_decimal_mark(texts: Iterable[str | None]) -> str | None:
    """Separador decimal que usa todo el informe. None si no hay pistas o se contradicen."""
    found = {
        mark
        for text in texts
        for token in _NUMBER_RE.findall(text or "")
        if (mark := _decimal_mark_of(token))
    }
    return found.pop() if len(found) == 1 else None


def parse_number(token: str, decimal_mark: str | None) -> ParsedNumber:
    own_mark = _decimal_mark_of(token)
    ambiguous = own_mark is None and decimal_mark is None and any(c in token for c in ".,")
    # Sin pistas se toma como miles, que es lo habitual acá, y queda marcado para revisar.
    mark = own_mark or decimal_mark or ("," if "." in token else ".")
    thousands = "." if mark == "," else ","
    return ParsedNumber(Decimal(token.replace(thousands, "").replace(mark, ".")), ambiguous)


def parse_value(printed: str, decimal_mark: str | None) -> ParsedNumber:
    """Número de un resultado. "< 0,5" o "Negativo" no son un número, y no se inventa uno."""
    match = _VALUE_RE.fullmatch(_clean(printed))
    if match is None:
        return ParsedNumber(None)
    text = match[1]
    parsed = parse_number(text.lstrip("+-"), decimal_mark)
    if text.startswith("-") and parsed.value is not None:
        return ParsedNumber(-parsed.value, parsed.ambiguous)
    return parsed


def parse_reference(
    printed: str | None, unit: str | None, decimal_mark: str | None
) -> tuple[Decimal | None, Decimal | None]:
    """Mínimo y máximo de la referencia. (None, None) si falta o no es un único rango.

    Una referencia con varios rangos (por sexo, edad o riesgo) no se interpreta: elegir uno
    sería adivinar, y el valor se muestra sin clasificar. Si hay uno solo, la edad que lo
    acompaña ("Mayor a 19 años: 40 - 130") no cuenta.
    """
    text = _clean(printed or "")
    if unit and _clean(unit):
        text = text.replace(_clean(unit), " ")  # "4 - 10 10^3/µL": la unidad tiene números
    text = _AGE_RE.sub(" ", text.replace("%", " "))  # "70% - 130%"
    numbers = len(_NUMBER_RE.findall(text))
    if numbers == 2 and (match := _RANGE_RE.search(text)):
        low = parse_number(match[1], decimal_mark).value
        high = parse_number(match[2], decimal_mark).value
        if low is not None and high is not None and low <= high:
            return low, high
    elif numbers == 1 and (match := _UPPER_RE.search(text)):
        return None, parse_number(match[1], decimal_mark).value
    elif numbers == 1 and (match := _LOWER_RE.search(text)):
        return parse_number(match[1], decimal_mark).value, None
    return None, None


def value_in_text(printed: str, text: str) -> bool:
    """El valor aparece en el texto del PDF, como número suelto y no como parte de otro."""
    match = _VALUE_RE.fullmatch(_clean(printed))
    if match is None:
        return normalize_name(printed) in normalize_name(text)
    token = re.escape(match[1].lstrip("+-"))
    return re.search(rf"(?<![\d.,]){token}(?![.,]?\d)", text) is not None
