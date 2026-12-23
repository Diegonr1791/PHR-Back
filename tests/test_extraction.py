"""Lectura con IA: pedido, ejecución en segundo plano, errores y recuperación."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.api import deps
from app.core.errors import AppError
from app.core.reader import Reader, ReaderError, Reading, RemoteFile, Report, ReportRow
from app.core.storage import LocalStorage, Storage
from app.models import ExtractionRun, LabResult, MedicalRecord, User
from app.services import extraction
from app.services.extraction import ExtractionRunner, SessionFactory, run_extraction
from tests.test_auth import (  # noqa: F401  (make_client y _reset_rate_limit son fixtures)
    SETTINGS,
    ClientFactory,
    _reset_rate_limit,
    assert_error,
    csrf,
    login_as,
    make_client,
    make_user,
)
from tests.test_records import make_pdf, make_record, upload

LIMIT = 3


def make_report(*names: str, study_date: date | None = date(2026, 6, 10)) -> Report:
    return Report(
        study_date=study_date,
        institution="Laboratorio Inventado",
        rows=[
            ReportRow(
                section=None,
                raw_name=name,
                raw_value="97",
                raw_unit="mg/dL",
                raw_reference="70 - 90",
                page=1,
            )
            for name in names
        ],
    )


class FakeReader:
    """Devuelve o lanza, en orden, lo que se le cargue en `answers`."""

    model = "test-model"

    def __init__(self) -> None:
        self.answers: list[Report | Exception] = []
        self.uploaded: list[tuple[str, bytes]] = []
        self.deleted: list[str] = []
        self.upload_errors: list[Exception] = []
        self.delete_error: Exception | None = None

    async def upload(
        self, stream: AsyncIterator[bytes], *, content_type: str, size: int
    ) -> RemoteFile:
        content = b"".join([chunk async for chunk in stream])
        assert len(content) == size
        if self.upload_errors:
            raise self.upload_errors.pop(0)
        self.uploaded.append((content_type, content))
        return RemoteFile(f"files/{len(self.uploaded)}", "uri", content_type)

    async def read(self, files: list[RemoteFile]) -> Reading:
        assert len(files) == len(self.uploaded)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Reading(answer, input_tokens=10, output_tokens=20)

    async def delete(self, file: RemoteFile) -> None:
        if self.delete_error:
            raise self.delete_error
        self.deleted.append(file.name)


class FakeRunner(ExtractionRunner):
    """Anota lo que se pone en marcha, sin correrlo."""

    def __init__(self) -> None:
        self.started: list[uuid.UUID] = []
        self.active: set[uuid.UUID] = set()

    def is_active(self, run_id: uuid.UUID) -> bool:
        return run_id in self.active

    def start(self, run_id: uuid.UUID, storage: Storage, reader: Reader) -> None:
        self.started.append(run_id)


@pytest.fixture(autouse=True)
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Las pausas entre reintentos se anotan y no se esperan."""
    done: list[float] = []

    async def sleep(seconds: float) -> None:
        done.append(seconds)

    monkeypatch.setattr("app.services.extraction.asyncio.sleep", sleep)
    return done


@pytest.fixture
def reader() -> FakeReader:
    return FakeReader()


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path)


@pytest.fixture
async def sessions(db_session: AsyncSession) -> SessionFactory:
    """Sesiones nuevas sobre la transacción del test, que se revierte al final."""
    return async_sessionmaker(
        await db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
def client(
    make_client: ClientFactory,  # noqa: F811
    storage: LocalStorage,
    reader: FakeReader,
    runner: FakeRunner,
) -> AsyncClient:
    client = make_client(SETTINGS.model_copy(update={"ai_daily_limit": LIMIT}))
    app: Any = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[deps._storage] = lambda: storage
    app.dependency_overrides[deps._reader] = lambda: reader
    app.dependency_overrides[deps.get_extraction_runner] = lambda: runner
    return client


@pytest.fixture
async def user(client: AsyncClient, db_session: AsyncSession) -> User:
    user = await make_user(db_session)
    login_as(client, user)
    client.headers.update(await csrf(client))
    return user


@pytest.fixture
async def record(client: AsyncClient, user: User, db_session: AsyncSession) -> MedicalRecord:
    """Un estudio en `draft` con un PDF que nombra la glucosa."""
    record = await make_record(db_session, user)
    response = await upload(client, record.id, make_pdf("Glucosa 97 mg/dL"))
    assert response.status_code == 201
    return record


async def make_run(db: AsyncSession, record: MedicalRecord, **overrides: Any) -> ExtractionRun:
    run = ExtractionRun(record_id=record.id, model="m", prompt_version="1", **overrides)
    db.add(run)
    if run.status in (None, "queued", "running"):
        record.status = "processing"
    await db.commit()
    await db.refresh(run)
    return run


async def execute(
    db: AsyncSession,
    sessions: SessionFactory,
    storage: Storage,
    reader: FakeReader,
    run: ExtractionRun,
) -> None:
    await db.commit()
    await run_extraction(sessions, storage, reader, run.id)
    await db.refresh(run)
    record = await db.get(MedicalRecord, run.record_id)
    await db.refresh(record)


# --- Pedir la lectura -------------------------------------------------------------


async def test_request(
    client: AsyncClient, record: MedicalRecord, runner: FakeRunner, db_session: AsyncSession
) -> None:
    response = await client.post(f"/v1/records/{record.id}/extract")

    assert response.status_code == 202
    assert response.json() == {"status": "processing", "error_code": None}
    run = await db_session.scalar(select(ExtractionRun).filter_by(record_id=record.id))
    assert run is not None
    assert (run.status, run.model, run.prompt_version) == ("queued", "test-model", "1")
    assert runner.started == [run.id]


@pytest.mark.parametrize("status", ["processing", "needs_review", "confirmed"])
async def test_request_in_wrong_status(
    client: AsyncClient,
    record: MedicalRecord,
    runner: FakeRunner,
    db_session: AsyncSession,
    status: str,
) -> None:
    record.study_date, record.confirmed_at = date(2026, 6, 10), datetime.now(UTC)
    record.status = status
    await db_session.flush()

    response = await client.post(f"/v1/records/{record.id}/extract")

    assert_error(response, 409, "invalid_record_status")
    assert runner.started == []


async def test_request_without_files(
    client: AsyncClient, user: User, record: MedicalRecord, db_session: AsyncSession
) -> None:
    empty = await make_record(db_session, user)
    assert_error(await client.post(f"/v1/records/{empty.id}/extract"), 409, "no_files")

    [file] = (await client.get(f"/v1/records/{record.id}")).json()["files"]
    await client.post(f"/v1/records/{record.id}/files/{file['id']}/remove")
    assert_error(await client.post(f"/v1/records/{record.id}/extract"), 409, "no_files")


async def test_request_without_reader(
    client: AsyncClient, record: MedicalRecord, db_session: AsyncSession
) -> None:
    app: Any = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[deps._reader] = lambda: None

    response = await client.post(f"/v1/records/{record.id}/extract")

    assert_error(response, 503, "ai_unavailable")
    await db_session.refresh(record)
    assert record.status == "draft"


async def test_daily_limit(
    client: AsyncClient, user: User, record: MedicalRecord, db_session: AsyncSession
) -> None:
    """Cuentan las del usuario en las últimas 24 horas, también las que fallaron."""
    old = datetime.now(UTC) - timedelta(hours=25)
    await make_run(db_session, record, status="failed", created_at=old)
    stranger = await make_record(db_session, await make_user(db_session))
    await make_run(db_session, stranger, status="failed")
    for _ in range(LIMIT - 1):
        await make_run(db_session, record, status="failed")
    assert (await client.post(f"/v1/records/{record.id}/extract")).status_code == 202

    record.status = "failed"
    await db_session.commit()

    assert_error(await client.post(f"/v1/records/{record.id}/extract"), 429, "ai_daily_limit")


@pytest.mark.parametrize(("method", "suffix"), [("POST", "extract"), ("GET", "status")])
async def test_access(
    client: AsyncClient, user: User, db_session: AsyncSession, method: str, suffix: str
) -> None:
    stranger = await make_record(db_session, await make_user(db_session))

    response = await client.request(method, f"/v1/records/{stranger.id}/{suffix}")
    assert_error(response, 404, "record_not_found")

    client.cookies.delete("access_token")
    response = await client.request(method, f"/v1/records/{stranger.id}/{suffix}")
    assert_error(response, 401, "not_authenticated")


async def test_request_requires_csrf(client: AsyncClient, record: MedicalRecord) -> None:
    del client.headers["X-CSRF-Token"]

    assert_error(await client.post(f"/v1/records/{record.id}/extract"), 403, "csrf_failed")


# --- Ejecutar ---------------------------------------------------------------------


async def test_success(
    client: AsyncClient,
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
) -> None:
    run = await make_run(db_session, record)
    report = make_report("Glucosa", "Análisis raro")
    reader.answers = [report]

    await execute(db_session, sessions, storage, reader, run)

    assert (run.status, run.attempts, run.error_code) == ("succeeded", 1, None)
    assert (run.input_tokens, run.output_tokens) == (10, 20)
    assert run.raw_response == report.model_dump(mode="json")
    assert run.started_at is not None and run.finished_at is not None
    [(content_type, _)] = reader.uploaded
    assert content_type == "application/pdf"
    assert reader.deleted == ["files/1"]

    body = (await client.get(f"/v1/records/{record.id}")).json()
    assert body["status"] == "needs_review"
    assert body["study_date"] == "2026-06-10"
    assert body["laboratory"] == "Laboratorio Inventado"
    assert body["error_code"] is None
    assert [result["name_printed"] for result in body["results"]] == ["Glucosa", "Análisis raro"]
    first = body["results"][0]
    assert (first["value_printed"], first["value_numeric"]) == ("97", 97.0)
    assert (first["ref_low"], first["ref_high"], first["level"]) == (70.0, 90.0, "high")
    assert first["source"] == "ai"
    assert "unknown_biomarker" in body["results"][1]["issues"]


async def test_future_date_is_left_empty(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
) -> None:
    run = await make_run(db_session, record)
    reader.answers = [make_report("Glucosa", study_date=date(2999, 1, 1))]

    await execute(db_session, sessions, storage, reader, run)

    assert (record.status, record.study_date) == ("needs_review", None)


async def test_clips_what_does_not_fit(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
) -> None:
    run = await make_run(db_session, record)
    report = make_report("x\x00" * 300)
    report.rows[0].raw_unit = "u" * 80
    report.institution = "L" * 400
    reader.answers = [report]

    await execute(db_session, sessions, storage, reader, run)

    assert record.status == "needs_review"
    result = await db_session.scalar(select(LabResult).filter_by(record_id=record.id))
    assert result is not None and result.name_printed == "x" * 255


async def test_retries_while_saturated(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
    pauses: list[float],
) -> None:
    run = await make_run(db_session, record)
    busy = ReaderError("ai_unavailable", retryable=True)
    reader.upload_errors = [busy]
    reader.answers = [busy, busy, make_report("Glucosa")]

    await execute(db_session, sessions, storage, reader, run)

    assert run.status == "succeeded"
    assert pauses == [5, 5, 10]
    assert len(reader.uploaded) == 1  # el archivo no se vuelve a subir


async def test_gives_up_after_all_retries(
    client: AsyncClient,
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
    pauses: list[float],
) -> None:
    run = await make_run(db_session, record)
    reader.answers = [ReaderError("ai_unavailable", retryable=True)] * 20

    await execute(db_session, sessions, storage, reader, run)

    assert (run.status, run.error_code) == ("failed", "ai_unavailable")
    assert pauses == list(extraction.RETRY_DELAYS)
    assert reader.deleted == ["files/1"]
    body = (await client.get(f"/v1/records/{record.id}/status")).json()
    assert body == {"status": "failed", "error_code": "ai_unavailable"}
    # Se puede pedir de nuevo sin volver a subir nada.
    assert (await client.post(f"/v1/records/{record.id}/extract")).status_code == 202


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (ReaderError("ai_quota_exceeded"), "ai_quota_exceeded"),
        (ReaderError("ai_invalid_response"), "ai_invalid_response"),
        (AppError(503, "storage_unavailable"), "storage_unavailable"),
        (make_report(), "not_a_lab_report"),
        (RuntimeError("Glucosa 97"), "internal_error"),
    ],
)
async def test_failures(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
    pauses: list[float],
    caplog: pytest.LogCaptureFixture,
    answer: Report | Exception,
    code: str,
) -> None:
    run = await make_run(db_session, record)
    reader.answers = [answer]

    with caplog.at_level(logging.DEBUG, logger="app"):
        await execute(db_session, sessions, storage, reader, run)

    assert (record.status, run.status, run.error_code) == ("failed", "failed", code)
    assert pauses == []
    assert reader.deleted == ["files/1"]
    assert "Glucosa" not in caplog.text


async def test_failed_cleanup_does_not_matter(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
) -> None:
    run = await make_run(db_session, record)
    reader.answers = [make_report("Glucosa")]
    reader.delete_error = ReaderError("ai_unavailable")

    await execute(db_session, sessions, storage, reader, run)

    assert run.status == "succeeded"


# --- Reinicios --------------------------------------------------------------------


def expired() -> dict[str, Any]:
    past = datetime.now(UTC) - timedelta(seconds=1)
    return {"status": "running", "attempts": 1, "lease_expires_at": past}


def current() -> dict[str, Any]:
    return {**expired(), "lease_expires_at": datetime.now(UTC) + timedelta(minutes=1)}


@pytest.mark.parametrize(
    ("values", "active", "restarts"),
    [
        ({"status": "queued"}, False, True),
        ({"status": "queued"}, True, False),
        (expired(), False, True),
        (expired(), True, False),
        (current(), False, False),
    ],
)
async def test_status_restarts_interrupted(
    client: AsyncClient,
    record: MedicalRecord,
    db_session: AsyncSession,
    runner: FakeRunner,
    values: dict[str, Any],
    active: bool,
    restarts: bool,
) -> None:
    run = await make_run(db_session, record, **values)
    if active:
        runner.active.add(run.id)

    response = await client.get(f"/v1/records/{record.id}/status")

    assert response.json() == {"status": "processing", "error_code": None}
    assert runner.started == ([run.id] if restarts else [])


async def test_second_attempt(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
) -> None:
    run = await make_run(db_session, record, **expired())
    reader.answers = [make_report("Glucosa")]

    await execute(db_session, sessions, storage, reader, run)

    assert (run.status, run.attempts) == ("succeeded", 2)


async def test_interrupted_twice(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
) -> None:
    run = await make_run(db_session, record, **{**expired(), "attempts": 2})

    await execute(db_session, sessions, storage, reader, run)

    assert (record.status, run.error_code) == ("failed", "interrupted")
    assert reader.uploaded == []


async def test_does_not_take_a_running_one(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
) -> None:
    run = await make_run(db_session, record, **current())

    await execute(db_session, sessions, storage, reader, run)

    assert (run.status, run.attempts) == ("running", 1)
    assert reader.uploaded == []


async def test_late_execution_does_not_save(
    record: MedicalRecord,
    db_session: AsyncSession,
    sessions: SessionFactory,
    storage: LocalStorage,
    reader: FakeReader,
) -> None:
    """Si otra ejecución tomó la lectura mientras esta esperaba, solo guarda la otra."""
    run = await make_run(db_session, record)

    class Overtaken(FakeReader):
        async def read(self, files: list[RemoteFile]) -> Reading:
            async with sessions() as db:
                other = await db.get(ExtractionRun, run.id)
                assert other is not None
                other.attempts += 1
                await db.commit()
            return await super().read(files)

    late = Overtaken()
    late.answers = [make_report("Glucosa")]

    await execute(db_session, sessions, storage, late, run)

    assert (record.status, run.status, run.attempts) == ("processing", "running", 2)
    assert await db_session.scalar(select(LabResult).filter_by(record_id=record.id)) is None


async def test_runner_goes_one_by_one(
    db_engine: AsyncEngine,
    storage: LocalStorage,
    reader: FakeReader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running, most, finished = 0, 0, []
    release = asyncio.Event()

    async def fake_run(_: Any, __: Any, ___: Any, run_id: uuid.UUID) -> None:
        nonlocal running, most
        running += 1
        most = max(most, running)
        await release.wait()
        running -= 1
        finished.append(run_id)

    monkeypatch.setattr(extraction, "run_extraction", fake_run)
    runner = ExtractionRunner(async_sessionmaker(db_engine))
    first, second = uuid.uuid4(), uuid.uuid4()
    for run_id in (first, second, first):  # pedir dos veces la misma no la duplica
        runner.start(run_id, storage, reader)
    tasks = list(runner._tasks.values())

    assert runner.is_active(first) and runner.is_active(second)
    release.set()
    await asyncio.gather(*tasks)

    assert (most, finished) == (1, [first, second])
    assert not runner.is_active(first)
