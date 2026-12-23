"""Catálogo de análisis: el general más los propios de cada persona."""

from collections.abc import Sequence
from decimal import Decimal

from fastapi import status
from sqlalchemy import case, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.lab_text import normalize_name, normalize_unit
from app.models import Biomarker, BiomarkerAlias, BiomarkerUnit, User
from app.models.biomarker import BIOMARKER_SECTIONS
from app.schemas.biomarkers import BiomarkerCreateRequest
from app.services.lab_review import load_catalog


async def list_biomarkers(db: AsyncSession, user: User) -> Sequence[Biomarker]:
    """Por sección y en el orden habitual de un informe; los propios, al final de la suya."""
    sections = {section: order for order, section in enumerate(BIOMARKER_SECTIONS)}
    result = await db.scalars(
        select(Biomarker)
        .where(or_(Biomarker.user_id.is_(None), Biomarker.user_id == user.id))
        .order_by(
            case(sections, value=Biomarker.section),
            Biomarker.user_id.is_not(None),
            Biomarker.position,
            Biomarker.name,
        )
    )
    return result.all()


async def create_biomarker(db: AsyncSession, user: User, data: BiomarkerCreateRequest) -> Biomarker:
    """Agrega un análisis propio, para poder graficarlo."""
    alias = normalize_name(data.name)
    catalog = await load_catalog(db, user.id)
    if catalog.find(alias) or any(
        normalize_name(entry.name) == alias for entry in catalog.entries.values()
    ):
        raise AppError(status.HTTP_409_CONFLICT, "biomarker_exists")

    biomarker = Biomarker(
        user_id=user.id,
        name=data.name,
        section=data.section,
        canonical_unit=data.canonical_unit,
    )
    db.add(biomarker)
    try:
        await db.flush()
    except IntegrityError as exc:  # dos pedidos iguales a la vez
        await db.rollback()
        raise AppError(status.HTTP_409_CONFLICT, "biomarker_exists") from exc
    db.add_all(
        [
            BiomarkerAlias(biomarker_id=biomarker.id, user_id=user.id, alias=alias),
            BiomarkerUnit(
                biomarker_id=biomarker.id,
                unit=normalize_unit(data.canonical_unit),
                factor=Decimal(1),
            ),
        ]
    )
    await db.commit()
    await db.refresh(biomarker)
    return biomarker
