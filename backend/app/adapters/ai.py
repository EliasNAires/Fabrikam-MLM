from typing import Any, Protocol

from openai import AsyncOpenAI

from app.config import Settings


class AIClient(Protocol):
    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]: ...


class MockAIClient:
    """Local mock AI adapter to avoid burning the 10,000 TPM Azure OpenAI quota."""

    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        return {"mock": True}


class AzureOpenAIClient:
    """Server-side Azure OpenAI /responses client (always sends store=False)."""

    def __init__(self, settings: Settings) -> None:
        self._deployment = settings.azure_openai_deployment
        self._tpm_limit = settings.openai_tpm_limit
        self._client = AsyncOpenAI(
            base_url=settings.azure_openai_endpoint,
            api_key=settings.azure_openai_api_key,
        )

    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        raise NotImplementedError("Structured /responses extraction is implemented in Task 06.")


def create_ai_client(settings: Settings) -> AIClient:
    if settings.mock_ai:
        return MockAIClient()
    return AzureOpenAIClient(settings)
