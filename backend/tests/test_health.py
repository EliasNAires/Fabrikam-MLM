import httpx
import pytest

from app.api.health import check_blob_dependency, check_db_dependency
from app.main import app


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    app.dependency_overrides.clear()


async def test_health_returns_ok_when_db_and_blob_succeed() -> None:
    async def ok_check() -> None:
        return None

    app.dependency_overrides[check_db_dependency] = lambda: ok_check
    app.dependency_overrides[check_blob_dependency] = lambda: ok_check

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok", "blob": "ok"}


async def test_health_returns_503_when_db_fails() -> None:
    async def fail_db() -> None:
        raise RuntimeError("db unavailable")

    async def ok_blob() -> None:
        return None

    app.dependency_overrides[check_db_dependency] = lambda: fail_db
    app.dependency_overrides[check_blob_dependency] = lambda: ok_blob

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "db": "error", "blob": "ok"}


async def test_health_returns_503_when_blob_fails() -> None:
    async def ok_db() -> None:
        return None

    async def fail_blob() -> None:
        raise RuntimeError("azurite unavailable")

    app.dependency_overrides[check_db_dependency] = lambda: ok_db
    app.dependency_overrides[check_blob_dependency] = lambda: fail_blob

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "db": "ok", "blob": "error"}
