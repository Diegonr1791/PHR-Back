from decimal import Decimal

import pytest

from app.core.lab_values import (
    detect_decimal_mark,
    parse_reference,
    parse_value,
    value_in_text,
)


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["1,28", "6.500"], ","),
        (["1.28", "6,500"], "."),
        (["4.850.000"], ","),
        (["1.234,5"], ","),
        (["0.950"], "."),
        (["97", None, "Negativo", "1.234"], None),  # nada que lo delate
        (["1,28", "0.95"], None),  # se contradicen
    ],
)
def test_detect_decimal_mark(texts: list[str | None], expected: str | None) -> None:
    assert detect_decimal_mark(texts) == expected


@pytest.mark.parametrize(
    ("printed", "mark", "expected", "ambiguous"),
    [
        ("97", None, "97", False),
        ("1,28", ",", "1.28", False),
        ("1.28", None, "1.28", False),
        ("6.500", ",", "6500", False),
        ("6.500", ".", "6.5", False),
        ("6.500", None, "6500", True),
        ("6,500", None, "6500", True),
        ("4.850.000", None, "4850000", False),
        ("1.234,5", None, "1234.5", False),
        ("118 *", ",", "118", False),
        ("* 118", ",", "118", False),
        ("118 (H)", ",", "118", False),
        ("↑ 118", ",", "118", False),
        ("58 %", ",", "58", False),
        ("-1,5", ",", "-1.5", False),
        ("−1,5", ",", "-1.5", False),  # noqa: RUF001
        ("< 0,5", ",", None, False),
        ("> 1000", ",", None, False),
        ("Negativo", ",", None, False),
        ("Muestra hemolizada", ",", None, False),
        ("2 - 4", ",", None, False),
        ("12/80", ",", None, False),
        ("", ",", None, False),
    ],
)
def test_parse_value(printed: str, mark: str | None, expected: str | None, ambiguous: bool) -> None:
    parsed = parse_value(printed, mark)

    assert parsed.value == (Decimal(expected) if expected is not None else None)
    assert parsed.ambiguous is ambiguous


@pytest.mark.parametrize(
    ("printed", "unit", "low", "high"),
    [
        ("70 - 110", "mg/dL", "70", "110"),
        ("70 – 110 mg/dL", "mg/dL", "70", "110"),  # noqa: RUF001
        ("(0,70 a 1,20)", None, "0.70", "1.20"),
        ("4.000 - 10.000", "/mm³", "4000", "10000"),
        ("4,0 - 10,0 10^3/µL", "10^3/µL", "4.0", "10.0"),
        ("Normal: 70 a 110", None, "70", "110"),
        ("< 200", None, None, "200"),
        ("70-130%", "%", "70", "130"),
        ("70% - 130%", None, "70", "130"),
        ("70 % a 130 %", "% act.", "70", "130"),
        ("Hasta 200", None, None, "200"),
        ("menor de 200", None, None, "200"),
        ("Menor o igual a 200", None, None, "200"),
        ("> 40", None, "40", None),
        ("Mayor de 40", None, "40", None),
        ("H: 0,70 - 1,20 / M: 0,50 - 0,90", None, None, None),
        ("Deseable < 200, límite 200 - 239", None, None, None),
        ("Masculino: Mayor a 19 años: 40 - 130 U/L", "U/L", "40", "130"),
        ("Mayores de 18 años: hasta 200", None, None, "200"),
        ("18 a 60 años: 0,70 - 1,20", None, "0.70", "1.20"),
        ("Hasta 130 (> 19 años)", None, None, "130"),
        ("40 a 130 mayores de 19 años", None, "40", "130"),
        ("Mayor o igual a 6 meses: > 40", None, "40", None),
        ("Mayor a 19 años", None, None, None),
        ("Hasta 19 años: 60 - 300. Mayor a 19 años: 40 - 130", None, None, None),
        ("Masculino: 40 - 130 / Femenino: 35 - 105", None, None, None),
        ("110 - 70", None, None, None),
        ("Negativo", None, None, None),
        ("200", None, None, None),
        ("", None, None, None),
        (None, None, None, None),
    ],
)
def test_parse_reference(
    printed: str | None, unit: str | None, low: str | None, high: str | None
) -> None:
    expected = tuple(Decimal(limit) if limit else None for limit in (low, high))

    assert parse_reference(printed, unit, ",") == expected


@pytest.mark.parametrize(
    ("printed", "text", "expected"),
    [
        ("97", "Glucosa 97 mg/dL", True),
        ("97", "Glucosa 197 mg/dL", False),
        ("97", "Glucosa 97,5 mg/dL", False),
        ("97", "El valor es 97.", True),
        ("7,5", "Glucosa 97,5", False),
        ("118 *", "Glucosa 118", True),
        ("Negativo", "Resultado: NEGATIVO", True),
        ("Positivo", "Resultado: negativo", False),
    ],
)
def test_value_in_text(printed: str, text: str, expected: bool) -> None:
    assert value_in_text(printed, text) is expected
