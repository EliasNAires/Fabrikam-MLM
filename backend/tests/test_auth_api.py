from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest

from app.config import get_settings
from app.models import User
from app.services import seed as seed_module
from app.services.auth import SESSION_COOKIE_NAME
from app.services.seed import (
    DEFAULT_CONSULTANT_SEED_PASSWORD,
    DEFAULT_MANAGER_SEED_PASSWORD,
    seed_users,
)
from tests.conftest import AsyncSessionAdapter


async def test_me_returns_401_without_session(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/api/auth/me")
    assert response.status_code == 401


async def test_login_sets_httponly_cookie_and_authenticates_me(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, User],
) -> None:
    clara = seeded_users["clara.whitfield@fabrikam.example"]

    login = await api_client.post(
        "/api/auth/login",
        json={
            "email": "  CLARA.WHITFIELD@fabrikam.example ",
            "password": DEFAULT_CONSULTANT_SEED_PASSWORD,
        },
    )

    assert login.status_code == 200
    assert login.json() == {
        "id": str(clara.id),
        "email": "clara.whitfield@fabrikam.example",
        "name": "Clara Whitfield",
        "role": "consultant",
    }
    set_cookie = login.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()

    me = await api_client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "clara.whitfield@fabrikam.example"
    assert me.json()["role"] == "consultant"


async def test_login_rejects_wrong_password_and_unknown_email_with_same_error(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, User],
) -> None:
    wrong_pw = await api_client.post(
        "/api/auth/login",
        json={"email": "clara.whitfield@fabrikam.example", "password": "wrong"},
    )
    unknown_email = await api_client.post(
        "/api/auth/login",
        json={"email": "nobody@fabrikam.example", "password": DEFAULT_CONSULTANT_SEED_PASSWORD},
    )

    assert wrong_pw.status_code == 401
    assert unknown_email.status_code == 401
    assert wrong_pw.json() == unknown_email.json()
    assert SESSION_COOKIE_NAME not in wrong_pw.cookies


async def test_logout_clears_session_cookie(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, User],
) -> None:
    await api_client.post(
        "/api/auth/login",
        json={
            "email": "daniel.okafor@fabrikam.example",
            "password": DEFAULT_MANAGER_SEED_PASSWORD,
        },
    )
    assert (await api_client.get("/api/auth/me")).status_code == 200

    logout = await api_client.post("/api/auth/logout")
    assert logout.status_code == 204

    after = await api_client.get("/api/auth/me")
    assert after.status_code == 401


async def test_me_rejects_tampered_cookie(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, User],
) -> None:
    api_client.cookies.set(SESSION_COOKIE_NAME, "not-a-valid-token")
    response = await api_client.get("/api/auth/me")
    assert response.status_code == 401


async def test_seed_users_is_idempotent(db_session: AsyncSessionAdapter) -> None:
    first = await seed_users(
        db_session,  # type: ignore[arg-type]
        consultant_password=DEFAULT_CONSULTANT_SEED_PASSWORD,
        manager_password=DEFAULT_MANAGER_SEED_PASSWORD,
    )
    second = await seed_users(
        db_session,  # type: ignore[arg-type]
        consultant_password=DEFAULT_CONSULTANT_SEED_PASSWORD,
        manager_password=DEFAULT_MANAGER_SEED_PASSWORD,
    )

    assert len(first.created) == 3
    assert first.updated == []
    assert second.created == []
    assert second.updated == []


async def test_seed_users_assigns_distinct_role_passwords_and_stays_insert_only(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
) -> None:
    first = await seed_users(
        db_session,  # type: ignore[arg-type]
        consultant_password="consultant-secret-1",
        manager_password="manager-secret-1",
    )
    assert len(first.created) == 3
    assert first.updated == []

    # Each role authenticates with its own password and rejects the other role's password.
    clara_ok = await api_client.post(
        "/api/auth/login",
        json={"email": "clara.whitfield@fabrikam.example", "password": "consultant-secret-1"},
    )
    clara_wrong_role = await api_client.post(
        "/api/auth/login",
        json={"email": "clara.whitfield@fabrikam.example", "password": "manager-secret-1"},
    )
    daniel_ok = await api_client.post(
        "/api/auth/login",
        json={"email": "daniel.okafor@fabrikam.example", "password": "manager-secret-1"},
    )
    daniel_wrong_role = await api_client.post(
        "/api/auth/login",
        json={"email": "daniel.okafor@fabrikam.example", "password": "consultant-secret-1"},
    )
    assert clara_ok.status_code == 200
    assert clara_wrong_role.status_code == 401
    assert daniel_ok.status_code == 200
    assert daniel_wrong_role.status_code == 401

    # Re-running default seed with new passwords must NOT overwrite existing password hashes.
    second = await seed_users(
        db_session,  # type: ignore[arg-type]
        consultant_password="consultant-secret-2",
        manager_password="manager-secret-2",
    )
    assert second.created == []
    assert second.updated == []

    still_old = await api_client.post(
        "/api/auth/login",
        json={"email": "daniel.okafor@fabrikam.example", "password": "manager-secret-1"},
    )
    not_new = await api_client.post(
        "/api/auth/login",
        json={"email": "daniel.okafor@fabrikam.example", "password": "manager-secret-2"},
    )
    assert still_old.status_code == 200
    assert not_new.status_code == 401


async def test_seed_users_reset_passwords_rotates_existing_hashes(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
) -> None:
    await seed_users(
        db_session,  # type: ignore[arg-type]
        consultant_password="consultant-old",
        manager_password="manager-old",
    )

    rotated = await seed_users(
        db_session,  # type: ignore[arg-type]
        consultant_password="consultant-new",
        manager_password="manager-new",
        reset_passwords=True,
    )
    assert rotated.created == []
    assert len(rotated.updated) == 3

    # Old passwords fail, new distinct role passwords authenticate, cross-role fails.
    assert (
        await api_client.post(
            "/api/auth/login",
            json={"email": "clara.whitfield@fabrikam.example", "password": "consultant-old"},
        )
    ).status_code == 401
    assert (
        await api_client.post(
            "/api/auth/login",
            json={"email": "daniel.okafor@fabrikam.example", "password": "manager-old"},
        )
    ).status_code == 401
    assert (
        await api_client.post(
            "/api/auth/login",
            json={"email": "clara.whitfield@fabrikam.example", "password": "consultant-new"},
        )
    ).status_code == 200
    assert (
        await api_client.post(
            "/api/auth/login",
            json={"email": "clara.whitfield@fabrikam.example", "password": "manager-new"},
        )
    ).status_code == 401
    assert (
        await api_client.post(
            "/api/auth/login",
            json={"email": "daniel.okafor@fabrikam.example", "password": "manager-new"},
        )
    ).status_code == 200
    assert (
        await api_client.post(
            "/api/auth/login",
            json={"email": "daniel.okafor@fabrikam.example", "password": "consultant-new"},
        )
    ).status_code == 401


async def test_seed_cli_default_is_insert_only_and_reset_flag_rotates_without_leaking_secrets(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert seed_module.parse_args([]).reset_passwords is False
    assert seed_module.parse_args(["--reset-passwords"]).reset_passwords is True
    with pytest.raises(SystemExit) as exc_info:
        seed_module.parse_args(["--unknown-flag"])
    assert exc_info.value.code != 0

    @asynccontextmanager
    async def _fake_session() -> AsyncIterator[AsyncSessionAdapter]:
        yield db_session

    async def _noop_dispose() -> None:
        return None

    monkeypatch.setattr(seed_module, "get_session_factory", lambda: _fake_session)
    monkeypatch.setattr(seed_module, "dispose_engine", _noop_dispose)

    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://fabrikam:fabrikam_dev@localhost:5432/fabrikam"
    )
    monkeypatch.setenv("SESSION_SECRET", "test-cli-session-secret")
    monkeypatch.setenv("SEED_CONSULTANT_PASSWORD", "cli-consultant-v1")
    monkeypatch.setenv("SEED_MANAGER_PASSWORD", "cli-manager-v1")
    get_settings.cache_clear()
    try:
        await seed_module._main([])
        out_initial = capsys.readouterr().out
        assert "Seeded 3 account(s)." in out_initial
        assert "cli-consultant-v1" not in out_initial
        assert "cli-manager-v1" not in out_initial
        assert "$2b$" not in out_initial

        monkeypatch.setenv("SEED_CONSULTANT_PASSWORD", "cli-consultant-v2")
        monkeypatch.setenv("SEED_MANAGER_PASSWORD", "cli-manager-v2")
        get_settings.cache_clear()

        # Default CLI invocation must remain strictly insert-only.
        await seed_module._main([])
        out_repeat = capsys.readouterr().out
        assert "Seeded 0 account(s)." in out_repeat
        assert (
            await api_client.post(
                "/api/auth/login",
                json={"email": "daniel.okafor@fabrikam.example", "password": "cli-manager-v1"},
            )
        ).status_code == 200

        # Explicit --reset-passwords rotates existing hashes without leaking secrets.
        await seed_module._main(["--reset-passwords"])
        out_reset = capsys.readouterr().out
        assert "Seeded 0 account(s); updated 3 password(s)." in out_reset
        assert "cli-consultant-v2" not in out_reset
        assert "cli-manager-v2" not in out_reset
        assert "$2b$" not in out_reset

        assert (
            await api_client.post(
                "/api/auth/login",
                json={"email": "daniel.okafor@fabrikam.example", "password": "cli-manager-v1"},
            )
        ).status_code == 401
        assert (
            await api_client.post(
                "/api/auth/login",
                json={"email": "daniel.okafor@fabrikam.example", "password": "cli-manager-v2"},
            )
        ).status_code == 200
        assert (
            await api_client.post(
                "/api/auth/login",
                json={"email": "clara.whitfield@fabrikam.example", "password": "cli-consultant-v2"},
            )
        ).status_code == 200
    finally:
        get_settings.cache_clear()
