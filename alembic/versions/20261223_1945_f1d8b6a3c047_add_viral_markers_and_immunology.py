"""add viral markers and immunology

Revision ID: f1d8b6a3c047
Revises: e4a7c2b91f36
Create Date: 2026-12-23 19:45:00.000000

Dos secciones nuevas, con sus análisis más pedidos. Muchos se informan con un texto ("No
reactivo") y no con un número: la unidad solo importa cuando hay un número.
"""
from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision: str = 'f1d8b6a3c047'
down_revision: str | None = 'e4a7c2b91f36'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIRAL, IMMUNOLOGY = "viral_markers", "immunology"

# Relación entre la muestra y el valor de corte: no tiene unidad, y cada equipo la nombra distinto.
INDEX = {"": "1", "s/co": "1", "coi": "1", "index": "1", "indice": "1"}
MIU_ML = {"mui/ml": "1", "miu/ml": "1", "ui/l": "1", "iu/l": "1"}
IU_ML = {"ui/ml": "1", "iu/ml": "1"}
U_ML = {"u/ml": "1"}
AU_ML = {"ua/ml": "1", "au/ml": "1"}
MG_DL = {"mg/dl": "1", "mg%": "1", "g/l": "100", "mg/l": "0.1"}

# (code, nombre, sección, unidad del gráfico, otros nombres, unidades y factor de conversión)
CATALOG: list[tuple[str, str, str, str, list[str], dict[str, str]]] = [
    # --- Marcadores virales ---
    ("hiv", "HIV 1 y 2", VIRAL, "",
     ["hiv 1 y 2", "hiv", "vih", "hiv 1 2", "vih 1 2", "vih 1 y 2", "hiv i ii", "anti hiv",
      "anti hiv 1 2", "ac anti hiv", "anticuerpos anti hiv", "hiv ag ac", "hiv ac ag",
      "hiv ag p24 ac", "hiv combo", "hiv 4ta generacion", "serologia hiv", "serologia para hiv"],
     INDEX),
    ("hbsag", "Hepatitis B: HBsAg", VIRAL, "",
     ["hepatitis b hbsag", "hbsag", "hbs ag", "ag hbs", "hepatitis b antigeno de superficie",
      "antigeno de superficie hepatitis b", "antigeno de superficie de hepatitis b",
      "hepatitis b antigeno superficie", "antigeno australiano"],
     INDEX),
    ("anti_hbs", "Hepatitis B: anti-HBs", VIRAL, "mUI/mL",
     ["hepatitis b anti hbs", "anti hbs", "antihbs", "hbsab", "hbs ac", "ac anti hbs",
      "anticuerpos anti hbs", "anti hbsag", "hepatitis b anticuerpo de superficie"],
     MIU_ML),
    ("anti_hbc_total", "Hepatitis B: anti-HBc total", VIRAL, "",
     ["hepatitis b anti hbc total", "anti hbc total", "anti hbc", "antihbc", "hbcab",
      "anti core", "anti core total", "hepatitis b anti hbc", "hepatitis b anti core",
      "hepatitis b anti core total", "ac anti hbc", "anticuerpos anti hbc"],
     INDEX),
    ("anti_hbc_igm", "Hepatitis B: anti-HBc IgM", VIRAL, "",
     ["hepatitis b anti hbc igm", "anti hbc igm", "anti core igm", "hepatitis b anti core igm"],
     INDEX),
    ("anti_hcv", "Hepatitis C: anti-HCV", VIRAL, "",
     ["hepatitis c anti hcv", "anti hcv", "antihcv", "hcv", "vhc", "anti vhc", "hepatitis c",
      "ac anti hcv", "anticuerpos anti hcv", "hepatitis c anticuerpos"],
     INDEX),
    ("anti_hav_igg", "Hepatitis A: IgG", VIRAL, "",
     ["hepatitis a igg", "anti hav igg", "hav igg", "hepatitis a anti hav igg",
      "anti hav total", "hepatitis a total"],
     INDEX),
    ("anti_hav_igm", "Hepatitis A: IgM", VIRAL, "",
     ["hepatitis a igm", "anti hav igm", "hav igm", "hepatitis a anti hav igm"], INDEX),
    ("cmv_igg", "Citomegalovirus IgG", VIRAL, "UA/mL",
     ["citomegalovirus igg", "cmv igg", "anti cmv igg"], AU_ML),
    ("cmv_igm", "Citomegalovirus IgM", VIRAL, "",
     ["citomegalovirus igm", "cmv igm", "anti cmv igm"], INDEX),
    ("ebv_vca_igg", "Epstein-Barr VCA IgG", VIRAL, "U/mL",
     ["epstein barr vca igg", "epstein barr igg", "vca igg", "ebv igg", "ebv vca igg"], U_ML),
    ("ebv_vca_igm", "Epstein-Barr VCA IgM", VIRAL, "U/mL",
     ["epstein barr vca igm", "epstein barr igm", "vca igm", "ebv igm", "ebv vca igm"], U_ML),
    ("rubella_igg", "Rubéola IgG", VIRAL, "UI/mL",
     ["rubeola igg", "anti rubeola igg"], IU_ML),
    # --- Inmunología ---
    ("crp", "Proteína C reactiva (PCR)", IMMUNOLOGY, "mg/L",
     ["proteina c reactiva pcr", "proteina c reactiva", "pcr", "pcr ultrasensible",
      "proteina c reactiva ultrasensible", "pcr cuantitativa",
      "proteina c reactiva cuantitativa"],
     {"mg/l": "1", "mg/dl": "10"}),
    ("rheumatoid_factor", "Factor reumatoideo", IMMUNOLOGY, "UI/mL",
     ["factor reumatoideo", "factor reumatoide", "fr", "factor reumatoideo cuantitativo"],
     {**IU_ML, **U_ML}),
    ("aslo", "ASTO", IMMUNOLOGY, "UI/mL",
     ["asto", "aslo", "antiestreptolisina o", "antiestreptolisina", "antiestreptolisinas o",
      "anti estreptolisina o"],
     {**IU_ML, **U_ML}),
    ("complement_c3", "Complemento C3", IMMUNOLOGY, "mg/dL",
     ["complemento c3", "c3", "c3 complemento", "complementemia c3"], MG_DL),
    ("complement_c4", "Complemento C4", IMMUNOLOGY, "mg/dL",
     ["complemento c4", "c4", "c4 complemento", "complementemia c4"], MG_DL),
    ("complement_ch50", "Complemento total (CH50)", IMMUNOLOGY, "U/mL",
     ["complemento total ch50", "ch50", "complemento total", "complemento hemolitico total",
      "complemento ch50"],
     U_ML),
    ("iga", "Inmunoglobulina A (IgA)", IMMUNOLOGY, "mg/dL",
     ["inmunoglobulina a iga", "inmunoglobulina a", "iga", "iga total", "iga serica"], MG_DL),
    ("igg", "Inmunoglobulina G (IgG)", IMMUNOLOGY, "mg/dL",
     ["inmunoglobulina g igg", "inmunoglobulina g", "igg", "igg total", "igg serica"], MG_DL),
    ("igm", "Inmunoglobulina M (IgM)", IMMUNOLOGY, "mg/dL",
     ["inmunoglobulina m igm", "inmunoglobulina m", "igm", "igm total", "igm serica"], MG_DL),
    ("ige_total", "Inmunoglobulina E (IgE)", IMMUNOLOGY, "UI/mL",
     ["inmunoglobulina e ige", "inmunoglobulina e", "ige", "ige total", "ige serica"],
     {**IU_ML, "ku/l": "1"}),
    ("ana", "Anticuerpos antinucleares (ANA)", IMMUNOLOGY, "",
     ["anticuerpos antinucleares ana", "anticuerpos antinucleares", "ana", "fan", "ana fan",
      "fan ana", "factor antinuclear", "ac antinucleares", "ana hep 2", "fan hep 2"],
     {"": "1"}),
    ("anti_dsdna", "Anti-ADN", IMMUNOLOGY, "UI/mL",
     ["anti adn", "anti dna", "anti dsdna", "anti adn nativo", "anti dna nativo",
      "anti adn doble cadena"],
     IU_ML),
    ("anti_ccp", "Anti-CCP", IMMUNOLOGY, "U/mL",
     ["anti ccp", "anti pcc", "anti peptido citrulinado", "anti peptido ciclico citrulinado",
      "anticuerpos anti ccp"],
     U_ML),
    ("anti_tpo", "Anti-TPO", IMMUNOLOGY, "UI/mL",
     ["anti tpo", "atpo", "antiperoxidasa", "anti peroxidasa", "anticuerpos anti tpo",
      "anticuerpos antiperoxidasa", "anti peroxidasa tiroidea", "ac anti tpo"],
     IU_ML),
    ("anti_thyroglobulin", "Anti-tiroglobulina", IMMUNOLOGY, "UI/mL",
     ["anti tiroglobulina", "antitiroglobulina", "atg", "anti tg",
      "anticuerpos antitiroglobulina", "anticuerpos anti tiroglobulina"],
     IU_ML),
    ("anti_ttg_iga", "Antitransglutaminasa IgA", IMMUNOLOGY, "U/mL",
     ["antitransglutaminasa iga", "anti transglutaminasa iga", "transglutaminasa iga",
      "anticuerpos antitransglutaminasa iga", "antitransglutaminasa"],
     U_ML),
    ("vdrl", "VDRL", IMMUNOLOGY, "", ["vdrl", "vdrl cuantitativa", "usr"], {"": "1"}),
    ("chagas", "Chagas", IMMUNOLOGY, "",
     ["chagas", "serologia chagas", "serologia para chagas", "anti chagas",
      "anti trypanosoma cruzi", "chagas eie", "chagas elisa", "chagas hai"],
     INDEX),
]

SECTION_CHECK = "ck_biomarkers_section_valid"
OLD_SECTIONS = "section IN ('clinical_chemistry', 'hematology', 'hemostasis')"
NEW_SECTIONS = (
    "section IN ('clinical_chemistry', 'hematology', 'hemostasis', 'viral_markers', 'immunology')"
)


def upgrade() -> None:
    op.drop_constraint(op.f(SECTION_CHECK), "biomarkers", type_="check")
    op.create_check_constraint(op.f(SECTION_CHECK), "biomarkers", NEW_SECTIONS)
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
    last = conn.scalar(sa.select(sa.func.max(biomarkers.c.position)).where(
        biomarkers.c.code.is_not(None)))
    for position, (code, name, section, unit, aliases, units) in enumerate(CATALOG, start=last + 1):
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
    """Falla si ya hay resultados o análisis propios en estas secciones: no se borran datos."""
    conn = op.get_bind()
    codes = {"codes": [code for code, *_ in CATALOG]}
    for table in ("biomarker_aliases", "biomarker_units"):
        conn.execute(
            sa.text(
                f"DELETE FROM {table} WHERE biomarker_id IN "
                "(SELECT id FROM biomarkers WHERE code = ANY(:codes))"
            ),
            codes,
        )
    conn.execute(sa.text("DELETE FROM biomarkers WHERE code = ANY(:codes)"), codes)
    op.drop_constraint(op.f(SECTION_CHECK), "biomarkers", type_="check")
    op.create_check_constraint(op.f(SECTION_CHECK), "biomarkers", OLD_SECTIONS)
