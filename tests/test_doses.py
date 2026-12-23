"""Comparación de dosis escritas como texto libre."""

import pytest

from app.core.doses import compare_doses, medication_key


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("50 mg", "100 mg", "increased"),
        ("100 mg", "50mg", "decreased"),
        ("0,5 mg", "0.25 mg", "decreased"),
        ("75 mcg", "88 µg", "increased"),
        ("500 mg", "1 g", "increased"),
        ("2000 UI", "1000 ui", "decreased"),
        # La misma dosis, escrita de otra forma.
        ("50 mg", "50  MG", None),
        ("1000 mg", "1 g", None),
        ("0,5 mg", "500 mcg", None),
        ("media pastilla", "Media pastilla", None),
        # No se puede saber hacia dónde cambió.
        ("media pastilla", "1 pastilla", "changed"),
        ("50 mg", "10 gotas", "changed"),
        ("50/12,5 mg", "100/25 mg", "changed"),
        ("50 mg", "50 mg cada 12 horas", "changed"),
        ("1.500 mg", "2 mg", "changed"),
        ("50", "100", "changed"),
    ],
)
def test_compare_doses(before: str, after: str, expected: str | None) -> None:
    assert compare_doses(before, after) == expected


def test_medication_key() -> None:
    assert medication_key("LOSARTAN") == medication_key("Losartán")
    assert medication_key("Vitamina D3") != medication_key("Vitamina B12")
    # Un nombre sin letras latinas no se confunde con otro.
    assert medication_key("αβγ") != medication_key("δεζ")
