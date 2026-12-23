"""Modelos de SQLAlchemy.

Cada módulo de modelos se importa acá para que Alembic lo encuentre en `Base.metadata`.
"""

from app.db.base import Base
from app.models.audit import AUDIT_ACTIONS, AdminAuditLog
from app.models.biomarker import (
    BIOMARKER_SECTIONS,
    Biomarker,
    BiomarkerAlias,
    BiomarkerUnit,
)
from app.models.medication import MedicationItem, MedicationVisit
from app.models.record import (
    ATTACHMENT_TYPES,
    EXTRACTION_STATUSES,
    RECORD_STATUSES,
    RESULT_SOURCES,
    ExtractionRun,
    LabResult,
    MedicalRecord,
    RecordAttachment,
)
from app.models.user import AUTH_PROVIDERS, ROLES, User

__all__ = [
    "ATTACHMENT_TYPES",
    "AUDIT_ACTIONS",
    "AUTH_PROVIDERS",
    "BIOMARKER_SECTIONS",
    "EXTRACTION_STATUSES",
    "RECORD_STATUSES",
    "RESULT_SOURCES",
    "ROLES",
    "AdminAuditLog",
    "Base",
    "Biomarker",
    "BiomarkerAlias",
    "BiomarkerUnit",
    "ExtractionRun",
    "LabResult",
    "MedicalRecord",
    "MedicationItem",
    "MedicationVisit",
    "RecordAttachment",
    "User",
]
