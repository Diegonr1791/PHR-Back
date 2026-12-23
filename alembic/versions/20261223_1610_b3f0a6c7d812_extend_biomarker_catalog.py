"""extend biomarker catalog

Revision ID: b3f0a6c7d812
Revises: ecc62799e43f
Create Date: 2026-12-23 16:10:00.000000

Lo que faltó al probar el catálogo con los informes de la prueba de lectura: la protrombina en
porcentaje, que es otra medida y no la de segundos, y más nombres de análisis que ya estaban.
"""
from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision: str = 'b3f0a6c7d812'
down_revision: str | None = 'ecc62799e43f'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (code, nombre, sección, unidad del gráfico, otros nombres, unidades y factor de conversión)
CATALOG: list[tuple[str, str, str, str, list[str], dict[str, str]]] = [
    ("prothrombin_activity", "Protrombina (%)", "hemostasis", "%",
     ["protrombina", "tiempo de protrombina", "tp", "protrombina actividad",
      "actividad protrombinica", "actividad de protrombina", "concentracion de protrombina"],
     {"%": "1"}),
]

NEW_ALIASES: dict[str, list[str]] = {
    "total_cholesterol": ["col total"],
    "hdl_cholesterol": ["col hdl"],
    "ldl_cholesterol": ["col ldl"],
    "direct_bilirubin": ["bilirrubinemia directa"],
    "ast": ["asat", "got asat", "tgo asat", "asat got", "asat tgo"],
    "alt": ["alat", "gpt alat", "tgp alat", "alat gpt", "alat tgp"],
    "total_protein": ["proteinemia total"],
    "calcium": ["calcemia total"],
    "mchc": ["conc hb corpuscular media", "concentracion hb corpuscular media"],
    "rdw": ["indice de anisocitosis", "indice de anisocitosis rdw"],
    "inr": ["inr rin", "rin inr"],
}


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
    for code, aliases in NEW_ALIASES.items():
        biomarker_id = conn.scalar(sa.select(biomarkers.c.id).where(biomarkers.c.code == code))
        conn.execute(
            sa.insert(aliases_table),
            [{"biomarker_id": biomarker_id, "alias": alias} for alias in aliases],
        )


def downgrade() -> None:
    conn = op.get_bind()
    for code, aliases in NEW_ALIASES.items():
        conn.execute(
            sa.text(
                "DELETE FROM biomarker_aliases WHERE user_id IS NULL AND alias = ANY(:aliases) "
                "AND biomarker_id = (SELECT id FROM biomarkers WHERE code = :code)"
            ),
            {"aliases": aliases, "code": code},
        )
    for code, *_ in CATALOG:
        for table in ("biomarker_aliases", "biomarker_units"):
            conn.execute(
                sa.text(
                    f"DELETE FROM {table} WHERE biomarker_id = "
                    "(SELECT id FROM biomarkers WHERE code = :code)"
                ),
                {"code": code},
            )
        conn.execute(sa.text("DELETE FROM biomarkers WHERE code = :code"), {"code": code})
