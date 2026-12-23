"""Cliente de Gemini contra respuestas simuladas: nunca sale a la red."""

import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.reader import API_URL, GeminiReader, ReaderError, RemoteFile, get_reader

Handler = Callable[[httpx.Request], httpx.Response]
FILE = RemoteFile(name="files/abc", uri=f"{API_URL}/v1beta/files/abc", content_type="image/png")
REPORT = {
    "study_date": "2026-06-10",
    "institution": "Laboratorio Inventado",
    "rows": [
        {
            "section": None,
            "raw_name": "Glucosa",
            "raw_value": "97",
            "raw_unit": "mg/dL",
            "raw_reference": "70 - 110",
            "page": 1,
        }
    ],
}


def make_reader(handler: Handler) -> GeminiReader:
    client = httpx.AsyncClient(
        base_url=API_URL,
        headers={"x-goog-api-key": "test-key"},
        transport=httpx.MockTransport(handler),
    )
    return GeminiReader(client, "test-model")


def answer(text: str) -> httpx.Response:
    steps = [
        {"type": "thought"},
        {"type": "model_output", "content": [{"type": "text", "text": text}]},
    ]
    usage = {"total_input_tokens": 10, "total_output_tokens": 20}
    return httpx.Response(200, json={"steps": steps, "usage": usage})


async def chunks() -> AsyncIterator[bytes]:
    yield b"abc"
    yield b"def"


async def test_upload() -> None:
    requests: list[httpx.Request] = []
    upload_url = f"{API_URL}/upload/v1beta/files?upload_id=1"

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.headers["x-goog-upload-command"] == "start":
            return httpx.Response(200, headers={"x-goog-upload-url": upload_url})
        return httpx.Response(200, json={"file": {"name": FILE.name, "uri": FILE.uri}})

    file = await make_reader(handler).upload(chunks(), content_type="image/png", size=6)

    assert file == FILE
    start, content = requests
    assert start.headers["x-goog-upload-header-content-length"] == "6"
    assert start.headers["x-goog-upload-header-content-type"] == "image/png"
    assert str(content.url) == upload_url
    assert content.headers["content-length"] == "6"
    assert content.content == b"abcdef"


@pytest.mark.parametrize("url", ["", "https://example.com/upload"])
async def test_upload_only_to_google(url: str) -> None:
    reader = make_reader(lambda _: httpx.Response(200, headers={"x-goog-upload-url": url}))

    with pytest.raises(ReaderError, match="ai_unavailable"):
        await reader.upload(chunks(), content_type="image/png", size=6)


async def test_read() -> None:
    bodies: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return answer(json.dumps(REPORT))

    pdf = RemoteFile(name="files/pdf", uri="uri-pdf", content_type="application/pdf")
    reading = await make_reader(handler).read([pdf, FILE])

    assert reading.report.model_dump(mode="json") == REPORT
    assert (reading.input_tokens, reading.output_tokens) == (10, 20)
    [body] = bodies
    assert body["model"] == "test-model"
    assert body["store"] is False
    assert [part["type"] for part in body["input"]] == ["document", "image", "text"]
    assert body["response_format"]["schema"]["title"] == "Report"


@pytest.mark.parametrize(
    ("status", "text", "code", "retryable"),
    [
        (503, "high demand", "ai_unavailable", True),
        (500, "", "ai_unavailable", True),
        (400, "bad request", "ai_unavailable", False),
        (403, "bad key", "ai_unavailable", False),
        (429, "limit: 10 requests per minute", "ai_quota_exceeded", True),
        (429, "limit: 20 requests per day on Free Tier", "ai_quota_exceeded", False),
    ],
)
async def test_http_errors(status: int, text: str, code: str, retryable: bool) -> None:
    reader = make_reader(lambda _: httpx.Response(status, text=text))

    with pytest.raises(ReaderError) as error:
        await reader.read([FILE])

    assert (error.value.code, error.value.retryable) == (code, retryable)


async def test_network_error_is_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    with pytest.raises(ReaderError) as error:
        await make_reader(handler).read([FILE])

    assert (error.value.code, error.value.retryable) == ("ai_unavailable", True)


@pytest.mark.parametrize(
    "response",
    [
        answer('{"rows": [{"raw_name": "Glucosa", "raw_value": "97'),
        answer("{}"),
        answer(""),
        httpx.Response(200, json={"steps": None}),
        httpx.Response(200, json=[]),
        httpx.Response(200, text="no es json"),
    ],
)
async def test_invalid_answer_is_not_logged(
    response: httpx.Response, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="app"), pytest.raises(ReaderError) as error:
        await make_reader(lambda _: response).read([FILE])

    assert (error.value.code, error.value.retryable) == ("ai_invalid_response", False)
    assert "Glucosa" not in caplog.text


async def test_delete() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={})

    await make_reader(handler).delete(FILE)

    assert (requests[0].method, requests[0].url.path) == ("DELETE", "/v1beta/files/abc")


def test_needs_a_key() -> None:
    assert get_reader(Settings(gemini_api_key="")) is None
    reader = get_reader(Settings(gemini_api_key="test-key", gemini_model="other"))
    assert reader is not None and reader.model == "other"
