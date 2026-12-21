"""SQLAlchemy models.

Import every model module here so Alembic can discover it through `Base.metadata`.
"""

from app.db.base import Base

__all__ = ["Base"]
