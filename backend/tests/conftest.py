from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.ai import MockAIClient
from app.adapters.db import get_db_session
from app.api.templates import get_ai_client_dependency
from app.main import app
from app.models import Base, User
from app.services.auth import hash_password, normalize_email
from app.services.seed import (
    DEFAULT_CONSULTANT_SEED_PASSWORD,
    DEFAULT_MANAGER_SEED_PASSWORD,
    SEED_ACCOUNTS,
)

_ROLE_PASSWORDS = {
    "consultant": DEFAULT_CONSULTANT_SEED_PASSWORD,
    "manager": DEFAULT_MANAGER_SEED_PASSWORD,
}
_ROLE_PASSWORD_HASHES = {
    role: hash_password(password) for role, password in _ROLE_PASSWORDS.items()
}
_SEED_PASSWORD_BY_EMAIL = {
    normalize_email(account.email): _ROLE_PASSWORDS[account.role]
    for account in SEED_ACCOUNTS
}


def seed_password_for_email(email: str) -> str:
    return _SEED_PASSWORD_BY_EMAIL[normalize_email(email)]


class AsyncSessionAdapter:
    """Thin async facade over a synchronous SQLite Session for hermetic API tests."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, instance: Any) -> None:
        self._session.add(instance)

    def add_all(self, instances: Any) -> None:
        self._session.add_all(instances)

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        return self._session.execute(*args, **kwargs)

    async def scalar(self, *args: Any, **kwargs: Any) -> Any:
        return self._session.scalar(*args, **kwargs)

    async def scalars(self, *args: Any, **kwargs: Any) -> Any:
        return self._session.scalars(*args, **kwargs)

    async def get(self, *args: Any, **kwargs: Any) -> Any:
        return self._session.get(*args, **kwargs)

    async def delete(self, instance: Any) -> None:
        self._session.delete(instance)

    async def flush(self) -> None:
        self._session.flush()

    async def commit(self) -> None:
        self._session.commit()

    async def rollback(self) -> None:
        self._session.rollback()

    async def refresh(self, instance: Any, *args: Any, **kwargs: Any) -> None:
        self._session.refresh(instance, *args, **kwargs)

    def expire_all(self) -> None:
        self._session.expire_all()

    async def close(self) -> None:
        self._session.close()


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSessionAdapter]:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_conn: Any, _connection_record: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    sync_session = factory()
    adapter = AsyncSessionAdapter(sync_session)
    try:
        yield adapter
    finally:
        sync_session.close()
        engine.dispose()


@pytest.fixture
async def seeded_users(db_session: AsyncSessionAdapter) -> dict[str, User]:
    users: dict[str, User] = {}
    for account in SEED_ACCOUNTS:
        email = normalize_email(account.email)
        user = User(
            email=email,
            name=account.name,
            role=account.role,
            password_hash=_ROLE_PASSWORD_HASHES[account.role],
        )
        db_session.add(user)
        users[email] = user
    await db_session.commit()
    return users


@pytest.fixture
async def api_client(
    db_session: AsyncSessionAdapter,
) -> AsyncIterator[httpx.AsyncClient]:
    async def _override_db() -> AsyncIterator[AsyncSessionAdapter]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_ai_client_dependency] = MockAIClient
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()
