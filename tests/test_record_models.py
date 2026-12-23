import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Biomarker,
    BiomarkerAlias,
    BiomarkerUnit,
    ExtractionRun,
    LabResult,
    MedicalRecord,
    RecordAttachment,
    User,
)


@pytest.fixture
async def user(db_session: AsyncSession) -> User:
    user = User(
        email=f"user-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Ana Pérez",
        auth_provider="google",
        google_sub=uuid.uuid4().hex,
    )
    db_session.add(user)
    await db_session.flush()
    return user


@pytest.fixture
async def record(db_session: AsyncSession, user: User) -> MedicalRecord:
    record = MedicalRecord(user_id=user.id)
    db_session.add(record)
    await db_session.flush()
    await db_session.refresh(record)
    return record


@pytest.fixture
async def biomarker(db_session: AsyncSession, user: User) -> Biomarker:
    """Un análisis propio del usuario, para no depender del catálogo general."""
    biomarker = Biomarker(
        user_id=user.id, name="Ferritina", section="clinical_chemistry", canonical_unit="ng/mL"
    )
    db_session.add(biomarker)
    await db_session.flush()
    return biomarker


def make_attachment(record: MedicalRecord, **overrides: Any) -> RecordAttachment:
    data: dict[str, Any] = {
        "record_id": record.id,
        "position": 1,
        "storage_key": f"{record.user_id}/{record.id}/{uuid.uuid4()}",
        "original_name": "analisis.pdf",
        "content_type": "application/pdf",
        "size_bytes": 1024,
        "sha256": "a" * 64,
    }
    return RecordAttachment(**{**data, **overrides})


def make_result(record: MedicalRecord, **overrides: Any) -> LabResult:
    data: dict[str, Any] = {
        "record_id": record.id,
        "position": 1,
        "name_printed": "Ferritina",
        "value_printed": "97,5",
        "source": "ai",
    }
    return LabResult(**{**data, **overrides})


def make_run(record: MedicalRecord, **overrides: Any) -> ExtractionRun:
    data: dict[str, Any] = {"record_id": record.id, "model": "test", "prompt_version": "1"}
    return ExtractionRun(**{**data, **overrides})


async def assert_rejected(db: AsyncSession, row: object, constraint: str) -> None:
    db.add(row)
    with pytest.raises(IntegrityError, match=constraint):
        await db.flush()


async def test_record_defaults(record: MedicalRecord) -> None:
    assert record.status == "draft"
    assert record.revision == 0
    assert record.study_date is None
    assert record.deleted_at is None


async def test_confirmed_record(db_session: AsyncSession, user: User) -> None:
    db_session.add(
        MedicalRecord(
            user_id=user.id,
            status="confirmed",
            study_date=date(2026, 6, 10),
            confirmed_at=datetime.now(UTC),
        )
    )
    await db_session.flush()


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"status": "deleted"}, "ck_medical_records_status_valid"),
        (
            {"status": "confirmed", "confirmed_at": datetime.now(UTC)},
            "ck_medical_records_confirmed_has_dates",
        ),
        (
            {"status": "confirmed", "study_date": date(2026, 6, 10)},
            "ck_medical_records_confirmed_has_dates",
        ),
    ],
)
async def test_record_checks(
    db_session: AsyncSession, user: User, overrides: dict[str, Any], constraint: str
) -> None:
    await assert_rejected(db_session, MedicalRecord(user_id=user.id, **overrides), constraint)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"content_type": "text/html"}, "ck_record_attachments_content_type_valid"),
        ({"size_bytes": 0}, "ck_record_attachments_size_positive"),
    ],
)
async def test_attachment_checks(
    db_session: AsyncSession, record: MedicalRecord, overrides: dict[str, Any], constraint: str
) -> None:
    await assert_rejected(db_session, make_attachment(record, **overrides), constraint)


async def test_storage_key_is_unique(db_session: AsyncSession, record: MedicalRecord) -> None:
    db_session.add(make_attachment(record, storage_key="same"))
    await db_session.flush()

    await assert_rejected(
        db_session,
        make_attachment(record, storage_key="same"),
        "uq_record_attachments_storage_key",
    )


async def test_only_one_active_extraction(db_session: AsyncSession, record: MedicalRecord) -> None:
    db_session.add_all([make_run(record, status="failed"), make_run(record, status="running")])
    await db_session.flush()

    await assert_rejected(db_session, make_run(record), "uq_extraction_runs_active_record")


async def test_extraction_status_must_be_known(
    db_session: AsyncSession, record: MedicalRecord
) -> None:
    await assert_rejected(
        db_session, make_run(record, status="paused"), "ck_extraction_runs_status_valid"
    )


async def test_result_keeps_printed_and_exact_number(
    db_session: AsyncSession, record: MedicalRecord, biomarker: Biomarker
) -> None:
    result = make_result(
        record,
        biomarker_id=biomarker.id,
        value_numeric=Decimal("97.5"),
        ref_low=Decimal("20"),
        ref_high=Decimal("250"),
    )
    db_session.add(result)
    await db_session.flush()
    await db_session.refresh(result)

    assert result.value_printed == "97,5"
    assert result.value_numeric == Decimal("97.5")
    assert result.issues == []


async def test_result_without_number_or_biomarker(
    db_session: AsyncSession, record: MedicalRecord
) -> None:
    db_session.add(make_result(record, value_printed="< 0,5", ref_high=Decimal("1")))
    await db_session.flush()


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"source": "import"}, "ck_lab_results_source_valid"),
        (
            {"ref_low": Decimal("100"), "ref_high": Decimal("70")},
            "ck_lab_results_reference_ordered",
        ),
    ],
)
async def test_result_checks(
    db_session: AsyncSession, record: MedicalRecord, overrides: dict[str, Any], constraint: str
) -> None:
    await assert_rejected(db_session, make_result(record, **overrides), constraint)


async def test_record_with_data_cannot_be_deleted(
    db_session: AsyncSession, record: MedicalRecord
) -> None:
    """Solo bajas lógicas: la base impide borrar un estudio que tiene datos."""
    db_session.add(make_result(record))
    await db_session.flush()
    await db_session.delete(record)

    with pytest.raises(IntegrityError, match="fk_lab_results_record_id_medical_records"):
        await db_session.flush()


async def test_own_biomarker_name_is_unique_per_user(
    db_session: AsyncSession, user: User, biomarker: Biomarker
) -> None:
    await assert_rejected(
        db_session,
        Biomarker(user_id=user.id, name="FERRITINA", section="hematology", canonical_unit="ng/mL"),
        "uq_biomarkers_user_name",
    )


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"section": "urine", "code": "x"}, "ck_biomarkers_section_valid"),
        ({"section": "hematology"}, "ck_biomarkers_code_only_in_catalog"),
    ],
)
async def test_biomarker_checks(
    db_session: AsyncSession, overrides: dict[str, Any], constraint: str
) -> None:
    await assert_rejected(
        db_session, Biomarker(name="Otro", canonical_unit="", **overrides), constraint
    )


async def test_alias_is_unique_also_without_user(
    db_session: AsyncSession, user: User, biomarker: Biomarker
) -> None:
    db_session.add_all(
        [
            BiomarkerAlias(biomarker_id=biomarker.id, alias="ferritina"),
            BiomarkerAlias(biomarker_id=biomarker.id, alias="ferritina", user_id=user.id),
        ]
    )
    await db_session.flush()

    await assert_rejected(
        db_session,
        BiomarkerAlias(biomarker_id=biomarker.id, alias="ferritina"),
        "uq_biomarker_aliases_biomarker_user_alias",
    )


@pytest.mark.parametrize("alias", ["", "Ferritina", " ferritina"])
async def test_alias_must_be_normalized(
    db_session: AsyncSession, biomarker: Biomarker, alias: str
) -> None:
    await assert_rejected(
        db_session,
        BiomarkerAlias(biomarker_id=biomarker.id, alias=alias),
        "ck_biomarker_aliases_alias_normalized",
    )


async def test_unit_factor_must_be_positive(db_session: AsyncSession, biomarker: Biomarker) -> None:
    await assert_rejected(
        db_session,
        BiomarkerUnit(biomarker_id=biomarker.id, unit="ug/l", factor=Decimal(0)),
        "ck_biomarker_units_factor_positive",
    )
