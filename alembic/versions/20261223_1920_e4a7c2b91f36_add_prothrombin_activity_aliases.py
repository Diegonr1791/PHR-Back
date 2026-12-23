"""add prothrombin activity aliases

Revision ID: e4a7c2b91f36
Revises: b3f0a6c7d812
Create Date: 2026-12-23 19:20:00.000000

Otros nombres de la protrombina en porcentaje. "APP" es la sigla de actividad de protrombina
plasmática.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'e4a7c2b91f36'
down_revision: str | None = 'b3f0a6c7d812'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_ALIASES: dict[str, list[str]] = {
    "prothrombin_activity": [
        "app", "actividad protrombina", "actividad de protrombina plasmatica",
        "actividad protrombinica plasmatica", "tiempo de protrombina app",
    ],
}


def upgrade() -> None:
    seed(op.get_bind())


def seed(conn: sa.Connection) -> None:
    biomarkers = sa.table("biomarkers", sa.column("id"), sa.column("code"))
    aliases_table = sa.table("biomarker_aliases", sa.column("biomarker_id"), sa.column("alias"))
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
