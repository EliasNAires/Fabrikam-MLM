import asyncio
from collections.abc import Awaitable, Callable

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.identity.aio import DefaultAzureCredential
from azure.storage.blob import ContentSettings
from azure.storage.blob.aio import BlobServiceClient

from app.config import Settings


def create_blob_service_client(settings: Settings) -> BlobServiceClient:
    if settings.azure_storage_connection_string:
        return BlobServiceClient.from_connection_string(
            settings.azure_storage_connection_string
        )

    if settings.azure_storage_account_url:
        return BlobServiceClient(
            account_url=settings.azure_storage_account_url,
            credential=DefaultAzureCredential(),
        )

    raise ValueError(
        "Either AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT_URL must be configured."
    )


async def ensure_container_exists(settings: Settings) -> None:
    client = create_blob_service_client(settings)
    async with client:
        container_client = client.get_container_client(settings.azure_storage_container)
        try:
            await container_client.create_container()
        except ResourceExistsError:
            pass


async def upload_blob(
    settings: Settings,
    blob_path: str,
    data: bytes,
    *,
    content_type: str | None = None,
) -> None:
    client = create_blob_service_client(settings)
    content_settings = ContentSettings(content_type=content_type) if content_type else None
    async with client:
        container_client = client.get_container_client(settings.azure_storage_container)
        try:
            await container_client.upload_blob(
                name=blob_path,
                data=data,
                overwrite=True,
                content_settings=content_settings,
            )
        except ResourceNotFoundError:
            try:
                await container_client.create_container()
            except ResourceExistsError:
                pass
            await container_client.upload_blob(
                name=blob_path,
                data=data,
                overwrite=True,
                content_settings=content_settings,
            )


async def download_blob(settings: Settings, blob_path: str) -> bytes:
    client = create_blob_service_client(settings)
    async with client:
        container_client = client.get_container_client(settings.azure_storage_container)
        try:
            downloader = await container_client.download_blob(blob_path)
            return await downloader.readall()
        except ResourceNotFoundError as exc:
            raise FileNotFoundError(blob_path) from exc


async def delete_blob(settings: Settings, blob_path: str) -> None:
    client = create_blob_service_client(settings)
    async with client:
        container_client = client.get_container_client(settings.azure_storage_container)
        try:
            await container_client.delete_blob(blob_path)
        except ResourceNotFoundError:
            pass


async def delete_blobs_by_prefix(settings: Settings, prefix: str) -> None:
    client = create_blob_service_client(settings)
    async with client:
        container_client = client.get_container_client(settings.azure_storage_container)
        try:
            async for blob in container_client.list_blobs(name_starts_with=prefix):
                try:
                    await container_client.delete_blob(blob.name)
                except ResourceNotFoundError:
                    pass
        except ResourceNotFoundError:
            pass


DEFAULT_BLOB_DELETE_ATTEMPTS = 3
DEFAULT_BLOB_DELETE_BACKOFF_SECONDS = 0.15


async def retry_blob_delete(
    operation: Callable[[], Awaitable[None]],
    *,
    attempts: int = DEFAULT_BLOB_DELETE_ATTEMPTS,
    base_delay_seconds: float = DEFAULT_BLOB_DELETE_BACKOFF_SECONDS,
) -> None:
    """Retry transient Blob Storage deletion errors with short exponential backoff."""
    total_attempts = max(1, attempts)
    for attempt in range(1, total_attempts + 1):
        try:
            await operation()
            return
        except Exception:
            if attempt >= total_attempts:
                raise
            await asyncio.sleep(base_delay_seconds * (2 ** (attempt - 1)))
