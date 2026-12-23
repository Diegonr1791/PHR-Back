import uuid
from datetime import datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, in_check

BIOMARKER_SECTIONS: Final = (
    "clinical_chemistry",
    "hematology",
    "hemostasis",
    "viral_markers",
    "immunology",
)


class Biomarker(Base):
    """Un análisis del catálogo. Sin `user_id` es del catálogo general; con `user_id`, es propio
    de esa persona y nadie más lo ve.

    El porcentaje y el valor absoluto de la fórmula leucocitaria son dos análisis distintos.
    """

    __tablename__ = "biomarkers"
    __table_args__ = (
        CheckConstraint(in_check("section", BIOMARKER_SECTIONS), name="section_valid"),
        # `code` identifica a los del catálogo general; los propios no lo llevan.
        CheckConstraint("(user_id IS NULL) = (code IS NOT NULL)", name="code_only_in_catalog"),
        Index(
            "uq_biomarkers_user_name",
            "user_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    code: Mapped[str | None] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    section: Mapped[str] = mapped_column(String(30))
    # Unidad del gráfico, como se muestra. Vacía si el análisis no tiene unidad (RIN).
    canonical_unit: Mapped[str] = mapped_column(String(30))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def is_own(self) -> bool:
        return self.user_id is not None


class BiomarkerAlias(Base):
    """Otro nombre de un análisis, normalizado con `normalize_name`.

    Sin `user_id` vale para todos; con `user_id`, lo asignó esa persona y vale solo para ella.
    Un mismo nombre puede apuntar a dos análisis ("Neutrófilos"): los distingue la unidad.
    """

    __tablename__ = "biomarker_aliases"
    __table_args__ = (
        UniqueConstraint(
            "biomarker_id",
            "user_id",
            "alias",
            name="uq_biomarker_aliases_biomarker_user_alias",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("alias <> '' AND alias = lower(btrim(alias))", name="alias_normalized"),
        Index("ix_biomarker_aliases_alias", "alias"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    biomarker_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("biomarkers.id", ondelete="RESTRICT")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    alias: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BiomarkerUnit(Base):
    """Unidad aceptada para un análisis, normalizada con `normalize_unit`.

    `valor en la unidad del gráfico = valor impreso * factor`.
    """

    __tablename__ = "biomarker_units"
    __table_args__ = (CheckConstraint("factor > 0", name="factor_positive"),)

    biomarker_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("biomarkers.id", ondelete="RESTRICT"), primary_key=True
    )
    unit: Mapped[str] = mapped_column(String(30), primary_key=True)
    factor: Mapped[Decimal] = mapped_column(Numeric)
