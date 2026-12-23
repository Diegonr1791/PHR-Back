"""seed biomarker catalog

Revision ID: 7c41d9e0b2a5
Revises: 088233ea9554
Create Date: 2026-12-23 15:30:00.000000

Catálogo general: química clínica, hemograma y hemostasia. Los nombres y las unidades van ya
normalizados (`app/core/lab_text.py`); no se importa código de la app para que la migración no
cambie si cambia la app. Un test controla que coincidan.
"""
from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision: str = '7c41d9e0b2a5'
down_revision: str | None = '088233ea9554'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MG_DL = {"mg/dl": "1", "mg%": "1"}
G_DL = {"g/dl": "1", "gr/dl": "1", "g%": "1", "g/l": "0.1"}
ENZYME = {"u/l": "1", "ui/l": "1", "iu/l": "1"}
ELECTROLYTE = {"meq/l": "1", "mmol/l": "1"}
PERCENT = {"%": "1"}
SECONDS = {"segundos": "1", "segundo": "1", "seg": "1", "sec": "1", "s": "1"}
# Recuento de células por milímetro cúbico (igual a por microlitro).
CELLS = {
    "/mm3": "1", "mm3": "1", "/ul": "1", "cel/mm3": "1", "cel/ul": "1",
    "103/ul": "1000", "103/mm3": "1000", "k/ul": "1000", "mil/mm3": "1000",
    "mil/ul": "1000", "miles/mm3": "1000", "miles/ul": "1000", "109/l": "1000",
}

CHEMISTRY, HEMATOLOGY, HEMOSTASIS = "clinical_chemistry", "hematology", "hemostasis"

# (code, nombre, sección, unidad del gráfico, otros nombres, unidades y factor de conversión)
CATALOG: list[tuple[str, str, str, str, list[str], dict[str, str]]] = [
    # --- Química clínica ---
    ("glucose", "Glucosa", CHEMISTRY, "mg/dL",
     ["glucosa", "glucemia", "glicemia", "glucosa en ayunas", "glucemia en ayunas",
      "glucemia basal", "glucosa serica"],
     {**MG_DL, "mmol/l": "18.016"}),
    ("urea", "Urea", CHEMISTRY, "mg/dL",
     ["urea", "uremia", "urea serica"],
     {**MG_DL, "g/l": "100", "mmol/l": "6.006"}),
    ("creatinine", "Creatinina", CHEMISTRY, "mg/dL",
     ["creatinina", "creatininemia", "creatinina serica"],
     {**MG_DL, "mg/l": "0.1", "umol/l": "0.011312"}),
    ("uric_acid", "Ácido úrico", CHEMISTRY, "mg/dL",
     ["acido urico", "uricemia"],
     {**MG_DL, "mg/l": "0.1", "umol/l": "0.016811"}),
    ("total_cholesterol", "Colesterol total", CHEMISTRY, "mg/dL",
     ["colesterol total", "colesterol", "colesterolemia"],
     {**MG_DL, "g/l": "100", "mmol/l": "38.67"}),
    ("hdl_cholesterol", "Colesterol HDL", CHEMISTRY, "mg/dL",
     ["hdl", "colesterol hdl", "hdl colesterol", "c hdl", "hdl c", "colesterol de hdl"],
     {**MG_DL, "g/l": "100", "mmol/l": "38.67"}),
    ("ldl_cholesterol", "Colesterol LDL", CHEMISTRY, "mg/dL",
     ["ldl", "colesterol ldl", "ldl colesterol", "c ldl", "ldl c", "colesterol de ldl",
      "colesterol ldl calculado"],
     {**MG_DL, "g/l": "100", "mmol/l": "38.67"}),
    ("triglycerides", "Triglicéridos", CHEMISTRY, "mg/dL",
     ["trigliceridos", "trigliceridemia"],
     {**MG_DL, "g/l": "100", "mmol/l": "88.57"}),
    ("total_bilirubin", "Bilirrubina total", CHEMISTRY, "mg/dL",
     ["bilirrubina total", "bilirrubinemia total"],
     {**MG_DL, "mg/l": "0.1", "umol/l": "0.058467"}),
    ("direct_bilirubin", "Bilirrubina directa", CHEMISTRY, "mg/dL",
     ["bilirrubina directa", "bilirrubina conjugada"],
     {**MG_DL, "mg/l": "0.1", "umol/l": "0.058467"}),
    ("ast", "TGO (AST)", CHEMISTRY, "U/L",
     ["tgo ast", "ast tgo", "tgo", "ast", "got", "got ast", "ast got",
      "transaminasa glutamico oxalacetica", "transaminasa oxalacetica",
      "aspartato aminotransferasa"],
     ENZYME),
    ("alt", "TGP (ALT)", CHEMISTRY, "U/L",
     ["tgp alt", "alt tgp", "tgp", "alt", "gpt", "gpt alt", "alt gpt",
      "transaminasa glutamico piruvica", "transaminasa piruvica", "alanina aminotransferasa"],
     ENZYME),
    ("alkaline_phosphatase", "Fosfatasa alcalina", CHEMISTRY, "U/L",
     ["fosfatasa alcalina", "fal", "alp"], ENZYME),
    ("ggt", "Gamma GT (GGT)", CHEMISTRY, "U/L",
     ["gamma gt ggt", "ggt", "gamma gt", "gama gt", "gamma glutamil transferasa",
      "gamma glutamil transpeptidasa", "gammaglutamil transpeptidasa",
      "gammaglutamiltransferasa"],
     ENZYME),
    ("total_protein", "Proteínas totales", CHEMISTRY, "g/dL",
     ["proteinas totales", "proteina total", "proteinemia"], G_DL),
    ("albumin", "Albúmina", CHEMISTRY, "g/dL",
     ["albumina", "albuminemia", "albumina serica"], G_DL),
    ("sodium", "Sodio", CHEMISTRY, "mEq/L",
     ["sodio", "natremia", "na", "sodio serico"], ELECTROLYTE),
    ("potassium", "Potasio", CHEMISTRY, "mEq/L",
     ["potasio", "kalemia", "potasemia", "k", "potasio serico"], ELECTROLYTE),
    ("chloride", "Cloro", CHEMISTRY, "mEq/L",
     ["cloro", "cloruro", "cloremia", "cl", "cloro serico"], ELECTROLYTE),
    ("calcium", "Calcio", CHEMISTRY, "mg/dL",
     ["calcio", "calcemia", "calcio total", "calcio serico"],
     {**MG_DL, "mmol/l": "4.008"}),
    # --- Hemograma ---
    ("red_blood_cells", "Glóbulos rojos", HEMATOLOGY, "millones/mm³",
     ["globulos rojos", "hematies", "eritrocitos", "recuento de globulos rojos",
      "recuento de hematies", "recuento de eritrocitos", "rbc"],
     {"millones/mm3": "1", "millones/ul": "1", "mill/mm3": "1", "mill/ul": "1",
      "106/ul": "1", "106/mm3": "1", "m/ul": "1", "1012/l": "1",
      "/mm3": "0.000001", "/ul": "0.000001"}),
    ("hemoglobin", "Hemoglobina", HEMATOLOGY, "g/dL",
     ["hemoglobina", "hb", "hgb"], G_DL),
    ("hematocrit", "Hematocrito", HEMATOLOGY, "%",
     ["hematocrito", "hto", "hct"], {**PERCENT, "l/l": "100"}),
    ("mcv", "VCM", HEMATOLOGY, "fL",
     ["vcm", "volumen corpuscular medio", "mcv"], {"fl": "1", "um3": "1"}),
    ("mch", "HCM", HEMATOLOGY, "pg",
     ["hcm", "hemoglobina corpuscular media", "mch"], {"pg": "1"}),
    ("mchc", "CHCM", HEMATOLOGY, "g/dL",
     ["chcm", "ccmh", "ccmhb", "concentracion de hemoglobina corpuscular media",
      "concentracion corpuscular media de hemoglobina", "mchc"],
     {**G_DL, "%": "1"}),
    ("rdw", "RDW", HEMATOLOGY, "%",
     ["rdw", "rdw cv", "ade", "amplitud de distribucion eritrocitaria",
      "indice de distribucion eritrocitaria"],
     PERCENT),
    ("white_blood_cells", "Glóbulos blancos", HEMATOLOGY, "/mm³",
     ["globulos blancos", "leucocitos", "recuento de globulos blancos",
      "recuento de leucocitos", "wbc"],
     CELLS),
    ("neutrophils_percent", "Neutrófilos (%)", HEMATOLOGY, "%",
     ["neutrofilos", "neutrofilos segmentados", "segmentados neutrofilos"], PERCENT),
    ("neutrophils_absolute", "Neutrófilos (absoluto)", HEMATOLOGY, "/mm³",
     ["neutrofilos", "neutrofilos absoluto", "neutrofilos absolutos",
      "neutrofilos valor absoluto", "neutrofilos segmentados", "segmentados neutrofilos"],
     CELLS),
    ("lymphocytes_percent", "Linfocitos (%)", HEMATOLOGY, "%", ["linfocitos"], PERCENT),
    ("lymphocytes_absolute", "Linfocitos (absoluto)", HEMATOLOGY, "/mm³",
     ["linfocitos", "linfocitos absoluto", "linfocitos absolutos",
      "linfocitos valor absoluto"],
     CELLS),
    ("monocytes_percent", "Monocitos (%)", HEMATOLOGY, "%", ["monocitos"], PERCENT),
    ("monocytes_absolute", "Monocitos (absoluto)", HEMATOLOGY, "/mm³",
     ["monocitos", "monocitos absoluto", "monocitos absolutos", "monocitos valor absoluto"],
     CELLS),
    ("eosinophils_percent", "Eosinófilos (%)", HEMATOLOGY, "%", ["eosinofilos"], PERCENT),
    ("eosinophils_absolute", "Eosinófilos (absoluto)", HEMATOLOGY, "/mm³",
     ["eosinofilos", "eosinofilos absoluto", "eosinofilos absolutos",
      "eosinofilos valor absoluto"],
     CELLS),
    ("basophils_percent", "Basófilos (%)", HEMATOLOGY, "%", ["basofilos"], PERCENT),
    ("basophils_absolute", "Basófilos (absoluto)", HEMATOLOGY, "/mm³",
     ["basofilos", "basofilos absoluto", "basofilos absolutos", "basofilos valor absoluto"],
     CELLS),
    ("platelets", "Plaquetas", HEMATOLOGY, "/mm³",
     ["plaquetas", "recuento de plaquetas", "recuento plaquetario", "trombocitos", "plt"],
     CELLS),
    # --- Hemostasia ---
    ("prothrombin_time", "Tiempo de protrombina", HEMOSTASIS, "segundos",
     ["tiempo de protrombina", "tp", "tiempo de quick"], SECONDS),
    ("inr", "RIN", HEMOSTASIS, "",
     ["rin", "inr", "razon internacional normatizada", "razon internacional normalizada"],
     {"": "1"}),
    ("aptt", "KPTT (APTT)", HEMOSTASIS, "segundos",
     ["kptt aptt", "kptt", "aptt", "ttpa", "ttpk", "tiempo de tromboplastina parcial activada",
      "tiempo de tromboplastina parcial"],
     SECONDS),
    ("fibrinogen", "Fibrinógeno", HEMOSTASIS, "mg/dL",
     ["fibrinogeno", "fibrinogenemia"], {**MG_DL, "g/l": "100"}),
]


def upgrade() -> None:
    seed(op.get_bind())


def seed(conn: sa.Connection) -> None:
    biomarkers = sa.table(
        "biomarkers", sa.column("id"), sa.column("code"), sa.column("name"),
        sa.column("section"), sa.column("canonical_unit"), sa.column("position"),
    )
    aliases_table = sa.table("biomarker_aliases", sa.column("biomarker_id"), sa.column("alias"))
    units_table = sa.table(
        "biomarker_units", sa.column("biomarker_id"), sa.column("unit"),
        sa.column("factor", sa.Numeric()),
    )
    for position, (code, name, section, unit, aliases, units) in enumerate(CATALOG, start=1):
        biomarker_id = conn.scalar(
            sa.insert(biomarkers)
            .values(code=code, name=name, section=section, canonical_unit=unit, position=position)
            .returning(biomarkers.c.id)
        )
        conn.execute(
            sa.insert(aliases_table),
            [{"biomarker_id": biomarker_id, "alias": alias} for alias in aliases],
        )
        conn.execute(
            sa.insert(units_table),
            [
                {"biomarker_id": biomarker_id, "unit": key, "factor": Decimal(factor)}
                for key, factor in units.items()
            ],
        )


def downgrade() -> None:
    catalog = "SELECT id FROM biomarkers WHERE user_id IS NULL"
    op.execute(f"DELETE FROM biomarker_aliases WHERE biomarker_id IN ({catalog})")
    op.execute(f"DELETE FROM biomarker_units WHERE biomarker_id IN ({catalog})")
    op.execute("DELETE FROM biomarkers WHERE user_id IS NULL")
