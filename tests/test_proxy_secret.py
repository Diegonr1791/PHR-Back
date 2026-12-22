from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app

SECRET = "x" * 40


@pytest.fixture
async def staging_client() -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(environment="staging", proxy_secret=SECRET, jwt_secret=SECRET))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_rejects_requests_without_the_secret(staging_client: AsyncClient) -> None:
    response = await staging_client.get("/health/ready")

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


async def test_rejects_requests_with_a_wrong_secret(staging_client: AsyncClient) -> None:
    response = await staging_client.get("/docs", headers={"X-Proxy-Secret": "y" * 40})

    assert response.status_code == 403


async def test_accepts_requests_with_the_secret(staging_client: AsyncClient) -> None:
    response = await staging_client.get("/docs", headers={"X-Proxy-Secret": SECRET})

    assert response.status_code == 200


async def test_liveness_is_public_for_the_platform_health_check(
    staging_client: AsyncClient,
) -> None:
    response = await staging_client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_local_does_not_check_the_secret() -> None:
    app = create_app(Settings(environment="local"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/docs")

    assert response.status_code == 200
