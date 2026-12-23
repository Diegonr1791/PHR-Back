import pytest

from app.core.lab_text import normalize_name, normalize_unit


@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("GLUCEMIA", "glucemia"),
        ("  Ácido   Úrico ", "acido urico"),
        ("V.C.M.", "vcm"),
        ("Colesterol (HDL)", "colesterol hdl"),
        ("Gamma-GT", "gamma gt"),
        ("Neutrófilos %", "neutrofilos"),
        ("***", ""),
    ],
)
def test_normalize_name(printed: str, expected: str) -> None:
    assert normalize_name(printed) == expected


@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("mg/dL", "mg/dl"),
        ("mg / dl", "mg/dl"),
        ("x10³/µL", "103/ul"),
        ("10^3/uL", "103/ul"),
        ("10*3/μl", "103/ul"),
        ("\u00d710³/µL", "103/ul"),
        ("/mm³", "/mm3"),
        ("seg.", "seg"),
        ("%", "%"),
        ("", ""),
    ],
)
def test_normalize_unit(printed: str, expected: str) -> None:
    assert normalize_unit(printed) == expected
