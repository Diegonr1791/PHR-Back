"""Normalización de los textos impresos en los informes de laboratorio.

Cada laboratorio escribe distinto el mismo análisis y la misma unidad ("V.C.M." y "VCM",
"10³/µL" y "x10^3/ul"). Los otros nombres y las unidades del catálogo se guardan ya
normalizados, y lo que se lee de un informe se normaliza igual antes de buscarlo.
"""

import re
import unicodedata

# "% act.", "% de actividad", "por ciento": otras formas de escribir la misma unidad.
_PERCENT_RE = re.compile(r"%\(?(?:de)?act(?:ividad)?\)?|porciento|porcentaje")


def normalize_name(value: str) -> str:
    """Minúsculas, sin acentos ni puntuación: "Colesterol (HDL)" -> "colesterol hdl"."""
    decomposed = unicodedata.normalize("NFKD", value)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char)).lower()
    # Los puntos de una sigla se quitan sin separar: "V.C.M." es "vcm" y no "v c m".
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain.replace(".", "")).split())


def normalize_unit(value: str) -> str:
    """Forma única de una unidad: "x10³/µL", "10^3/uL" y "10*3 / ul" -> "103/ul"."""
    plain = unicodedata.normalize("NFKC", value).lower().replace("μ", "u")
    unit = re.sub(r"[\s.^*]", "", plain).removeprefix("x").removeprefix("\u00d7")
    return "%" if _PERCENT_RE.fullmatch(unit) else unit


def result_unit(name: str, value: str, unit: str | None, reference: str | None) -> str:
    """Unidad normalizada de un resultado.

    Si no tiene la suya, el "%" puede estar en el nombre, en el valor o en la referencia.
    """
    normalized = normalize_unit(unit or "")
    if not normalized and any("%" in text for text in (name, value, reference or "")):
        return "%"
    return normalized
