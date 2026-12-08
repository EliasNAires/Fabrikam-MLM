from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

AIProfile = Literal["azure", "personal"]

DEFAULT_CONSULTANT_SEED_PASSWORD = "fabrikam-consultant-dev"
DEFAULT_MANAGER_SEED_PASSWORD = "fabrikam-manager-dev"


def _extract_database_password(database_url: str | None) -> str | None:
    if not database_url:
        return None
    raw_password = urlsplit(database_url).password
    return unquote(raw_password) if raw_password is not None else None


def validate_seed_passwords(
    consultant_password: str,
    manager_password: str,
    *,
    database_url: str | None = None,
    reject_dev_defaults: bool = False,
) -> None:
    if not consultant_password.strip():
        raise ValueError("SEED_CONSULTANT_PASSWORD must not be blank.")
    if not manager_password.strip():
        raise ValueError("SEED_MANAGER_PASSWORD must not be blank.")
    if consultant_password == manager_password:
        raise ValueError("SEED_CONSULTANT_PASSWORD and SEED_MANAGER_PASSWORD must be distinct.")
    db_password = _extract_database_password(database_url)
    if db_password and (consultant_password == db_password or manager_password == db_password):
        raise ValueError(
            "SEED_CONSULTANT_PASSWORD and SEED_MANAGER_PASSWORD must differ from the "
            "DATABASE_URL password."
        )
    if reject_dev_defaults and (
        consultant_password == DEFAULT_CONSULTANT_SEED_PASSWORD
        or manager_password == DEFAULT_MANAGER_SEED_PASSWORD
    ):
        raise ValueError(
            "Non-default SEED_CONSULTANT_PASSWORD and SEED_MANAGER_PASSWORD are required "
            "when COOKIE_SECURE=true (dev default passwords are not allowed)."
        )


@dataclass(frozen=True)
class ActiveAIConfig:
    base_url: str
    api_key: str
    model: str
    tpm_limit: int


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str

    azure_storage_connection_string: str = ""
    azure_storage_account_url: str = ""
    azure_storage_container: str = "fabrikam-files"

    mock_ai: bool = True
    ai_profile: AIProfile = "azure"

    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = "EliasAires-EKQ7"
    openai_tpm_limit: int = 10000

    personal_openai_base_url: str = "https://api.openai.com/v1"
    personal_openai_api_key: str = ""
    personal_openai_model: str = "gpt-5.1-2025-11-13"
    personal_openai_tpm_limit: int = 100000

    session_secret: str
    cookie_secure: bool = False
    seed_consultant_password: str = DEFAULT_CONSULTANT_SEED_PASSWORD
    seed_manager_password: str = DEFAULT_MANAGER_SEED_PASSWORD
    applicationinsights_connection_string: str = ""

    def active_ai_config(self) -> ActiveAIConfig:
        if self.ai_profile == "personal":
            return ActiveAIConfig(
                base_url=self.personal_openai_base_url,
                api_key=self.personal_openai_api_key,
                model=self.personal_openai_model,
                tpm_limit=self.personal_openai_tpm_limit,
            )
        return ActiveAIConfig(
            base_url=self.azure_openai_endpoint,
            api_key=self.azure_openai_api_key,
            model=self.azure_openai_deployment,
            tpm_limit=self.openai_tpm_limit,
        )

    @model_validator(mode="after")
    def _validate_seed_passwords(self) -> "Settings":
        validate_seed_passwords(
            self.seed_consultant_password,
            self.seed_manager_password,
            database_url=self.database_url,
            reject_dev_defaults=self.cookie_secure,
        )
        return self

    @model_validator(mode="after")
    def _validate_ai_credentials(self) -> "Settings":
        if self.mock_ai:
            return self
        if self.ai_profile == "personal":
            if not self.personal_openai_api_key or not self.personal_openai_model:
                raise ValueError(
                    "PERSONAL_OPENAI_API_KEY and PERSONAL_OPENAI_MODEL are required when "
                    "MOCK_AI=false and AI_PROFILE=personal."
                )
        elif not self.azure_openai_endpoint or not self.azure_openai_api_key:
            raise ValueError(
                "AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY are required when "
                "MOCK_AI=false and AI_PROFILE=azure."
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
