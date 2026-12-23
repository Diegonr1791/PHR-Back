import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, in_check

RECORD_STATUSES: Final = ("draft", "processing", "needs_review", "confirmed", "failed")
ATTACHMENT_TYPES: Final = ("application/pdf", "image/jpeg", "image/png", "image/webp")
EXTRACTION_STATUSES: Final = ("queued", "running", "succeeded", "failed")
RESULT_SOURCES: Final = ("ai", "manual")


class MedicalRecord(Base):
    """Un estudio de laboratorio. Eliminarlo es una baja lógica (`deleted_at`) y se recupera."""

    __tablename__ = "medical_records"
    __table_args__ = (
        CheckConstraint(in_check("status", RECORD_STATUSES), name="status_valid"),
        # Sin fecha no hay lugar en los gráficos: nunca se completa sola, la pone el usuario.
        CheckConstraint(
            "status <> 'confirmed' OR (study_date IS NOT NULL AND confirmed_at IS NOT NULL)",
            name="confirmed_has_dates",
        ),
        # Lista de estudios y gráficos de una persona, sin los eliminados.
        Index(
            "ix_medical_records_user_study_date",
            "user_id",
            text("study_date DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    study_date: Mapped[date | None] = mapped_column(Date)
    laboratory: Mapped[str | None] = mapped_column(String(255))
    notes: Mapped[str | None] = mapped_column(Text)
    # Sube con cada guardado: si no coincide, otra pestaña guardó antes (`record_changed`).
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class RecordAttachment(Base):
    """Un archivo original del estudio. El contenido está en el almacenamiento, no en la base."""

    __tablename__ = "record_attachments"
    __table_args__ = (
        CheckConstraint(in_check("content_type", ATTACHMENT_TYPES), name="content_type_valid"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        Index("ix_record_attachments_record_position", "record_id", "position"),
        # Aviso de archivo repetido.
        Index("ix_record_attachments_sha256", "sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medical_records.id", ondelete="RESTRICT")
    )
    position: Mapped[int] = mapped_column(Integer)
    # Ruta en el bucket, armada solo con ids: el nombre original puede tener datos personales.
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    original_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    # Texto del PDF, para controlar lo que leyó la IA. Vacío en fotos y PDF escaneados.
    text_content: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExtractionRun(Base):
    """Una lectura de la IA. `raw_response` guarda lo que devolvió, antes de toda corrección."""

    __tablename__ = "extraction_runs"
    __table_args__ = (
        CheckConstraint(in_check("status", EXTRACTION_STATUSES), name="status_valid"),
        Index("ix_extraction_runs_record_created", "record_id", text("created_at DESC")),
        # Una sola lectura en curso por estudio, aunque lleguen dos pedidos a la vez.
        Index(
            "uq_extraction_runs_active_record",
            "record_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medical_records.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(20))
    raw_response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(50))
    # Avisos sobre todo el estudio (los de una fila van en `lab_results.issues`):
    # `[{"code": "missing_row", "name": "Glucosa"}, {"code": "no_text"}]`.
    warnings: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Pasada esta hora, una lectura `running` se da por cortada (reinicio del servidor).
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabResult(Base):
    """Un resultado del estudio: lo impreso, tal cual, y su versión en números.

    "Alto", "Bajo" y "Normal" no se guardan: se calculan con el valor y su referencia.
    """

    __tablename__ = "lab_results"
    __table_args__ = (
        CheckConstraint(in_check("source", RESULT_SOURCES), name="source_valid"),
        CheckConstraint("ref_low <= ref_high", name="reference_ordered"),
        Index("ix_lab_results_record_position", "record_id", "position"),
        # Evolución de un análisis.
        Index(
            "ix_lab_results_biomarker_record",
            "biomarker_id",
            "record_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("medical_records.id", ondelete="RESTRICT")
    )
    # Vacío si el análisis no se reconoce: se ve en el detalle, pero no en los gráficos.
    biomarker_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("biomarkers.id", ondelete="RESTRICT")
    )
    position: Mapped[int] = mapped_column(Integer)
    name_printed: Mapped[str] = mapped_column(String(255))
    value_printed: Mapped[str] = mapped_column(String(255))
    unit_printed: Mapped[str | None] = mapped_column(String(50))
    reference_printed: Mapped[str | None] = mapped_column(Text)
    # Vacío si el resultado no es un número ("< 0,5", "Negativo").
    value_numeric: Mapped[Decimal | None] = mapped_column(Numeric)
    ref_low: Mapped[Decimal | None] = mapped_column(Numeric)
    ref_high: Mapped[Decimal | None] = mapped_column(Numeric)
    # Códigos de los motivos por los que se marcó para revisar.
    issues: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    source: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def level(self) -> str | None:
        """Ubicación frente a la referencia del propio estudio, o None si no se puede saber."""
        value = self.value_numeric
        if value is None or (self.ref_low is None and self.ref_high is None):
            return None
        if self.ref_low is not None and value < self.ref_low:
            return "low"
        if self.ref_high is not None and value > self.ref_high:
            return "high"
        return "normal"
