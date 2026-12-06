import asyncio
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db import dispose_engine, get_session_factory
from app.config import get_settings
from app.models import User
from app.services.auth import hash_password, normalize_email


@dataclass(frozen=True)
class SeedAccount:
    email: str
    name: str
    role: str


DEFAULT_SEED_PASSWORD = "fabrikam-dev"

SEED_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        email="clara.whitfield@fabrikam.example",
        name="Clara Whitfield",
        role="consultant",
    ),
    SeedAccount(
        email="daniel.okafor@fabrikam.example",
        name="Daniel Okafor",
        role="manager",
    ),
    SeedAccount(
        email="priya.shah@fabrikam.example",
        name="Priya Shah",
        role="consultant",
    ),
)


async def seed_users(
    session: AsyncSession,
    default_password: str | None = None,
) -> list[User]:
    password = default_password or get_settings().seed_default_password
    created: list[User] = []
    for account in SEED_ACCOUNTS:
        email = normalize_email(account.email)
        existing = await session.scalar(select(User).where(User.email == email))
        if existing is not None:
            continue
        user = User(
            email=email,
            name=account.name,
            role=account.role,
            password_hash=hash_password(password),
        )
        session.add(user)
        created.append(user)
    if created:
        await session.commit()
    return created


async def _main() -> None:
    try:
        async with get_session_factory()() as session:
            created = await seed_users(session)
            print(f"Seeded {len(created)} account(s).")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())
