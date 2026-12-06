import pytest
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
