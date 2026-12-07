from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import RateLimitError
from pydantic import ValidationError

from app.adapters.ai import AzureOpenAIClient, MockAIClient, create_ai_client
from app.adapters.blob import create_blob_service_client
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


def test_settings_fails_fast_when_required_vars_missing() -> None:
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
