import argparse
import asyncio
from collections.abc import Sequence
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


DEFAULT_CONSULTANT_SEED_PASSWORD = "fabrikam-consultant-dev"
DEFAULT_MANAGER_SEED_PASSWORD = "fabrikam-manager-dev"


@dataclass(frozen=True)
class SeedResult:
    created: list[User]
    updated: list[User]


def default_seed_password_for_role(role: str) -> str:
    if role == "consultant":
        return DEFAULT_CONSULTANT_SEED_PASSWORD
    if role == "manager":
        return DEFAULT_MANAGER_SEED_PASSWORD
    raise ValueError(f"Unsupported seed role: {role!r}")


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


def _resolve_role_passwords(
    consultant_password: str | None,
    manager_password: str | None,
) -> dict[str, str]:
    settings = get_settings() if consultant_password is None or manager_password is None else None
    resolved_consultant = (
        settings.seed_consultant_password if consultant_password is None else consultant_password
    )
    resolved_manager = (
        settings.seed_manager_password if manager_password is None else manager_password
    )
    if not resolved_consultant.strip():
        raise ValueError("SEED_CONSULTANT_PASSWORD must not be blank.")
    if not resolved_manager.strip():
        raise ValueError("SEED_MANAGER_PASSWORD must not be blank.")
    if resolved_consultant == resolved_manager:
        raise ValueError("SEED_CONSULTANT_PASSWORD and SEED_MANAGER_PASSWORD must be distinct.")
    return {
        "consultant": resolved_consultant,
        "manager": resolved_manager,
    }


async def seed_users(
    session: AsyncSession,
    *,
    consultant_password: str | None = None,
    manager_password: str | None = None,
    reset_passwords: bool = False,
) -> SeedResult:
    role_passwords = _resolve_role_passwords(consultant_password, manager_password)
    created: list[User] = []
    updated: list[User] = []
    for account in SEED_ACCOUNTS:
        password = role_passwords.get(account.role)
        if password is None:
            raise ValueError(f"Unsupported seed role: {account.role!r}")
        email = normalize_email(account.email)
        existing = await session.scalar(select(User).where(User.email == email))
        if existing is not None:
            if reset_passwords:
                existing.password_hash = hash_password(password)
                updated.append(existing)
            continue
        user = User(
            email=email,
            name=account.name,
            role=account.role,
            password_hash=hash_password(password),
        )
        session.add(user)
        created.append(user)
    if created or updated:
        await session.commit()
    return SeedResult(created=created, updated=updated)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.services.seed",
        description=(
            "Seed default Fabrikam Consultant and Manager accounts (insert-only by default)."
        ),
    )
    parser.add_argument(
        "--reset-passwords",
        action="store_true",
        help=(
            "Update existing seeded account password hashes from "
            "SEED_CONSULTANT_PASSWORD and SEED_MANAGER_PASSWORD."
        ),
    )
    return parser.parse_args(argv)


async def _main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    try:
        async with get_session_factory()() as session:
            result = await seed_users(session, reset_passwords=args.reset_passwords)
            if args.reset_passwords:
                print(
                    f"Seeded {len(result.created)} account(s); "
                    f"updated {len(result.updated)} password(s)."
                )
            else:
                print(f"Seeded {len(result.created)} account(s).")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())
