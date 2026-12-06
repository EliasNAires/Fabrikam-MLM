import httpx

from app.models import User
from app.services.auth import SESSION_COOKIE_NAME
from app.services.seed import DEFAULT_SEED_PASSWORD, seed_users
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
        json={"email": "  CLARA.WHITFIELD@fabrikam.example ", "password": DEFAULT_SEED_PASSWORD},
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
        json={"email": "nobody@fabrikam.example", "password": DEFAULT_SEED_PASSWORD},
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
        json={"email": "daniel.okafor@fabrikam.example", "password": DEFAULT_SEED_PASSWORD},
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
    first = await seed_users(db_session, default_password=DEFAULT_SEED_PASSWORD)  # type: ignore[arg-type]
    second = await seed_users(db_session, default_password=DEFAULT_SEED_PASSWORD)  # type: ignore[arg-type]

    assert len(first) == 3
    assert second == []
