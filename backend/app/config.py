from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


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
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = "EliasAires-EKQ7"
    openai_tpm_limit: int = 10000

    session_secret: str
    cookie_secure: bool = False
    seed_default_password: str = "fabrikam-dev"

    @model_validator(mode="after")
    def _validate_ai_credentials(self) -> "Settings":
        if not self.mock_ai and (
            not self.azure_openai_endpoint or not self.azure_openai_api_key
        ):
            raise ValueError(
                "AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY are required when MOCK_AI=false."
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
