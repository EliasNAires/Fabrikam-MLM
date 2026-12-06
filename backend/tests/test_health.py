from collections.abc import AsyncIterator

import httpx
import pytest

from app.api.health import check_blob_dependency, check_db_dependency
from app.main import app


async def _ok_check() -> None:
    return None


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    app.dependency_overrides.clear()


@pytest.fixture
async def async_client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_health_returns_ok_when_db_and_blob_succeed(
    async_client: httpx.AsyncClient,
) -> None:
    app.dependency_overrides[check_db_dependency] = lambda: _ok_check
    app.dependency_overrides[check_blob_dependency] = lambda: _ok_check

    response = await async_client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok", "blob": "ok"}


async def test_health_returns_503_when_db_fails(
    async_client: httpx.AsyncClient,
) -> None:
    async def fail_db() -> None:
        raise RuntimeError("db unavailable")

    app.dependency_overrides[check_db_dependency] = lambda: fail_db
    app.dependency_overrides[check_blob_dependency] = lambda: _ok_check

    response = await async_client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "db": "error", "blob": "ok"}


async def test_health_returns_503_when_blob_fails(
    async_client: httpx.AsyncClient,
) -> None:
    async def fail_blob() -> None:
        raise RuntimeError("azurite unavailable")

    app.dependency_overrides[check_db_dependency] = lambda: _ok_check
    app.dependency_overrides[check_blob_dependency] = lambda: fail_blob

    response = await async_client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "db": "ok", "blob": "error"}
