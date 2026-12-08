from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import RateLimitError
from pydantic import ValidationError

from app.adapters import blob as blob_adapter
from app.adapters.ai import AzureOpenAIClient, MockAIClient, create_ai_client
from app.adapters.blob import (
    check_blob_container,
    close_blob_client,
    create_blob_service_client,
    download_blob,
    get_blob_service_client,
)
from app.config import Settings


def _base_env(**overrides: str) -> dict[str, str]:
    env = {
        "DATABASE_URL": "postgresql+asyncpg://fabrikam:fabrikam_dev@localhost:5432/fabrikam",
        "AZURE_STORAGE_CONNECTION_STRING": "UseDevelopmentStorage=true",
        "AZURE_STORAGE_ACCOUNT_URL": "",
        "AZURE_STORAGE_CONTAINER": "fabrikam-files",
        "MOCK_AI": "true",
        "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com/openai/v1/",
        "AZURE_OPENAI_API_KEY": "test-key",
        "AZURE_OPENAI_DEPLOYMENT": "EliasAires-EKQ7",
        "OPENAI_TPM_LIMIT": "10000",
        "SESSION_SECRET": "test-secret",
        "COOKIE_SECURE": "false",
    }
    env.update(overrides)
    return env


def test_settings_fails_fast_when_required_vars_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in (
        "DATABASE_URL",
        "SESSION_SECRET",
        "AZURE_STORAGE_CONNECTION_STRING",
        "AZURE_STORAGE_ACCOUNT_URL",
        "MOCK_AI",
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_settings_fails_fast_when_mock_ai_disabled_without_openai_credentials() -> None:
    with pytest.raises(ValidationError, match="AZURE_OPENAI"):
        Settings(
            _env_file=None,
            **_base_env(MOCK_AI="false", AZURE_OPENAI_API_KEY=""),
        )  # type: ignore[arg-type]


def test_settings_loads_valid_values() -> None:
    settings = Settings(_env_file=None, **_base_env())  # type: ignore[arg-type]
    assert settings.azure_storage_container == "fabrikam-files"
    assert settings.mock_ai is True
    assert settings.openai_tpm_limit == 10000
    assert settings.cookie_secure is False
    assert settings.seed_consultant_password == "fabrikam-consultant-dev"
    assert settings.seed_manager_password == "fabrikam-manager-dev"
    assert settings.seed_consultant_password != settings.seed_manager_password


def test_settings_rejects_blank_or_shared_seed_passwords() -> None:
    with pytest.raises(ValidationError, match="SEED_CONSULTANT_PASSWORD"):
        Settings(
            _env_file=None,
            **_base_env(SEED_CONSULTANT_PASSWORD="   "),
        )  # type: ignore[arg-type]

    with pytest.raises(ValidationError, match="SEED_MANAGER_PASSWORD"):
        Settings(
            _env_file=None,
            **_base_env(SEED_MANAGER_PASSWORD=""),
        )  # type: ignore[arg-type]

    with pytest.raises(ValidationError, match="distinct"):
        Settings(
            _env_file=None,
            **_base_env(
                SEED_CONSULTANT_PASSWORD="same-secret-password",
                SEED_MANAGER_PASSWORD="same-secret-password",
            ),
        )  # type: ignore[arg-type]

    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(
            _env_file=None,
            **_base_env(
                DATABASE_URL="postgresql+asyncpg://fabrikam:pg%2Fsecret@localhost:5432/fabrikam",
                SEED_CONSULTANT_PASSWORD="pg/secret",
                SEED_MANAGER_PASSWORD="distinct-manager-secret",
            ),
        )  # type: ignore[arg-type]

    with pytest.raises(ValidationError, match="dev default"):
        Settings(
            _env_file=None,
            **_base_env(COOKIE_SECURE="true"),
        )  # type: ignore[arg-type]

    prod_settings = Settings(
        _env_file=None,
        **_base_env(
            COOKIE_SECURE="true",
            SEED_CONSULTANT_PASSWORD="prod-consultant-secret",
            SEED_MANAGER_PASSWORD="prod-manager-secret",
        ),
    )  # type: ignore[arg-type]
    assert prod_settings.seed_consultant_password == "prod-consultant-secret"
    assert prod_settings.seed_manager_password == "prod-manager-secret"


def test_ai_factory_returns_mock_client_when_mock_ai_enabled() -> None:
    settings = Settings(_env_file=None, **_base_env(MOCK_AI="true"))  # type: ignore[arg-type]
    client = create_ai_client(settings)
    assert isinstance(client, MockAIClient)


def test_ai_factory_returns_azure_client_when_mock_ai_disabled() -> None:
    settings = Settings(_env_file=None, **_base_env(MOCK_AI="false"))  # type: ignore[arg-type]
    client = create_ai_client(settings)
    assert isinstance(client, AzureOpenAIClient)
    assert client._deployment == "EliasAires-EKQ7"


def test_ai_profile_personal_switches_credentials_and_validates_key() -> None:
    with pytest.raises(ValidationError, match="PERSONAL_OPENAI_API_KEY"):
        Settings(
            _env_file=None,
            **_base_env(MOCK_AI="false", AI_PROFILE="personal", PERSONAL_OPENAI_API_KEY=""),
        )  # type: ignore[arg-type]

    settings = Settings(
        _env_file=None,
        **_base_env(
            MOCK_AI="false",
            AI_PROFILE="personal",
            PERSONAL_OPENAI_API_KEY="sk-personal-test",
            PERSONAL_OPENAI_MODEL="gpt-4.1-mini",
            PERSONAL_OPENAI_BASE_URL="https://api.openai.com/v1",
        ),
    )  # type: ignore[arg-type]
    client = create_ai_client(settings)
    assert isinstance(client, AzureOpenAIClient)
    assert client._deployment == "gpt-4.1-mini"
    assert str(client._client.base_url).startswith("https://api.openai.com/v1")


def test_blob_factory_uses_connection_string_for_azurite() -> None:
    settings = Settings(
        _env_file=None,
        **_base_env(
            AZURE_STORAGE_CONNECTION_STRING="UseDevelopmentStorage=true",
            AZURE_STORAGE_ACCOUNT_URL="",
        ),
    )  # type: ignore[arg-type]
    client = create_blob_service_client(settings)
    assert "127.0.0.1:10000" in client.url


def test_blob_factory_uses_account_url_with_default_credential() -> None:
    settings = Settings(
        _env_file=None,
        **_base_env(
            AZURE_STORAGE_CONNECTION_STRING="",
            AZURE_STORAGE_ACCOUNT_URL="https://fabrikamstorage.blob.core.windows.net",
        ),
    )  # type: ignore[arg-type]
    client = create_blob_service_client(settings)
    assert client.url.startswith("https://fabrikamstorage.blob.core.windows.net")


def test_blob_factory_raises_when_neither_connection_string_nor_url_set() -> None:
    settings = Settings(
        _env_file=None,
        **_base_env(
            AZURE_STORAGE_CONNECTION_STRING="",
            AZURE_STORAGE_ACCOUNT_URL="",
        ),
    )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="AZURE_STORAGE"):
        create_blob_service_client(settings)


async def test_azure_openai_client_sends_store_false_and_retries_429_with_retry_after() -> None:
    settings = Settings(_env_file=None, **_base_env(MOCK_AI="false"))  # type: ignore[arg-type]
    slept: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    client = AzureOpenAIClient(settings, max_attempts=3, sleep=_fake_sleep)

    req = httpx.Request("POST", "https://example.openai.azure.com/openai/v1/responses")
    rate_limit_resp = httpx.Response(429, headers={"retry-after": "2.5"}, request=req)
    rate_limit_err = RateLimitError("rate limited", response=rate_limit_resp, body=None)

    create_mock = AsyncMock(
        side_effect=[rate_limit_err, SimpleNamespace(output_text='{"ok": true}')]
    )
    client._client.responses.create = create_mock  # type: ignore[method-assign]

    result = await client.generate_structured(
        instructions="Parse",
        input_text="outline",
        schema={"title": "TestSchema", "type": "object"},
    )

    assert result == {"ok": True}
    assert slept == [2.5]
    assert create_mock.await_count == 2
    assert create_mock.await_args_list[0].kwargs["store"] is False


async def test_shared_blob_client_reuses_credential_and_closes_both_on_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_credentials: list[object] = []
    created_clients: list[object] = []

    class FakeDownloader:
        async def readall(self) -> bytes:
            return b"payload"

    class FakeContainerClient:
        def __init__(self) -> None:
            self.get_properties_calls = 0
            self.create_container_calls = 0
            self.download_calls = 0

        async def get_container_properties(self) -> dict[str, str]:
            self.get_properties_calls += 1
            return {"name": "fabrikam-files"}

        async def create_container(self) -> None:
            self.create_container_calls += 1
            raise AssertionError("Read-only health check must never call create_container()")

        async def download_blob(self, _path: str) -> FakeDownloader:
            self.download_calls += 1
            return FakeDownloader()

    class FakeCredential:
        def __init__(self) -> None:
            self.closed = False
            created_credentials.append(self)

        async def close(self) -> None:
            self.closed = True

    class FakeBlobServiceClient:
        def __init__(self, *, account_url: str, credential: FakeCredential) -> None:
            self.url = account_url
            self.credential = credential
            self.closed = False
            self.container_client = FakeContainerClient()
            created_clients.append(self)

        def get_container_client(self, _name: str) -> FakeContainerClient:
            return self.container_client

        async def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(blob_adapter, "DefaultAzureCredential", FakeCredential)
    monkeypatch.setattr(blob_adapter, "BlobServiceClient", FakeBlobServiceClient)

    settings = Settings(
        _env_file=None,
        **_base_env(
            AZURE_STORAGE_CONNECTION_STRING="",
            AZURE_STORAGE_ACCOUNT_URL="https://fabrikamstorage.blob.core.windows.net",
        ),
    )  # type: ignore[arg-type]

    await close_blob_client()
    try:
        client_one = get_blob_service_client(settings)
        client_two = get_blob_service_client(settings)
        assert client_one is client_two
        assert len(created_clients) == 1
        assert len(created_credentials) == 1

        await check_blob_container(settings)
        data = await download_blob(settings, "positions/1/report.docx")
        assert data == b"payload"
        assert client_one.container_client.get_properties_calls == 1
        assert client_one.container_client.create_container_calls == 0
        assert client_one.container_client.download_calls == 1
        assert client_one.closed is False
        assert client_one.credential.closed is False
    finally:
        await close_blob_client()

    assert len(created_clients) == 1
    assert created_clients[0].closed is True  # type: ignore[attr-defined]
    assert created_credentials[0].closed is True  # type: ignore[attr-defined]


async def test_lifespan_closes_shared_blob_client_on_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import main as main_module

    events: list[str] = []

    async def _fake_recover(_factory: object) -> int:
        events.append("recover")
        return 0

    async def _fake_start() -> None:
        events.append("start")

    async def _fake_stop() -> None:
        events.append("stop")

    async def _fake_close_blob() -> None:
        events.append("close_blob")

    async def _fake_dispose() -> None:
        events.append("dispose")

    monkeypatch.setattr(main_module, "get_session_factory", lambda: object())
    monkeypatch.setattr(main_module, "recover_stuck_reports", _fake_recover)
    monkeypatch.setattr(main_module, "start_default_pipeline", _fake_start)
    monkeypatch.setattr(main_module, "stop_default_pipeline", _fake_stop)
    monkeypatch.setattr(main_module, "close_blob_client", _fake_close_blob)
    monkeypatch.setattr(main_module, "dispose_engine", _fake_dispose)

    async with main_module.lifespan(main_module.app):
        assert events == ["recover", "start"]

    assert events == ["recover", "start", "stop", "close_blob", "dispose"]
