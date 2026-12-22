from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI, Response
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.security_headers import SecurityHeadersMiddleware
from app.main import create_app

SECRET = "x" * 40


async def test_api_responses_carry_the_security_headers(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["strict-transport-security"].startswith("max-age=")
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


async def test_error_responses_carry_them_too(client: AsyncClient) -> None:
    response = await client.get("/v1/users/me")

    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert "content-security-policy" in response.headers


async def test_docs_skip_the_csp_so_swagger_can_load(client: AsyncClient) -> None:
    response = await client.get("/docs")

    assert response.status_code == 200
    assert "content-security-policy" not in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_a_header_set_by_the_route_is_kept() -> None:
    app = FastAPI()

    @app.get("/cached")
    async def cached(response: Response) -> dict[str, str]:
        response.headers["Cache-Control"] = "max-age=60"
        return {}

    app.add_middleware(SecurityHeadersMiddleware)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        response = await c.get("/cached")

    assert response.headers.get_list("cache-control") == ["max-age=60"]


@pytest.fixture
async def staging_client() -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(environment="staging", proxy_secret=SECRET, jwt_secret=SECRET))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_proxy_secret_rejections_carry_them(staging_client: AsyncClient) -> None:
    response = await staging_client.get("/v1/users/me")

    assert response.status_code == 403
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
