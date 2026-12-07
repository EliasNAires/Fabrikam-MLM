import asyncio
from collections.abc import Awaitable, Callable

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.identity.aio import DefaultAzureCredential
from azure.storage.blob import ContentSettings
from azure.storage.blob.aio import BlobServiceClient

from app.config import Settings

_blob_client: BlobServiceClient | None = None
_blob_credential: DefaultAzureCredential | None = None
_blob_config_key: tuple[str, str] | None = None


def _build_blob_client(
    settings: Settings,
) -> tuple[BlobServiceClient, DefaultAzureCredential | None]:
    if settings.azure_storage_connection_string:
        return (
            BlobServiceClient.from_connection_string(settings.azure_storage_connection_string),
            None,
        )

    if settings.azure_storage_account_url:
        credential = DefaultAzureCredential()
        return (
            BlobServiceClient(
                account_url=settings.azure_storage_account_url,
                credential=credential,
            ),
            credential,
        )

    raise ValueError(
        "Either AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT_URL must be configured."
    )


def create_blob_service_client(settings: Settings) -> BlobServiceClient:
    client, _credential = _build_blob_client(settings)
    return client


def get_blob_service_client(settings: Settings) -> BlobServiceClient:
    global _blob_client, _blob_credential, _blob_config_key
    config_key = (
        settings.azure_storage_connection_string,
        settings.azure_storage_account_url,
    )
    if _blob_client is not None and _blob_config_key == config_key:
        return _blob_client

    client, credential = _build_blob_client(settings)
    _blob_client = client
    _blob_credential = credential
    _blob_config_key = config_key
    return client


async def close_blob_client() -> None:
    global _blob_client, _blob_credential, _blob_config_key
    client = _blob_client
    credential = _blob_credential
    _blob_client = None
    _blob_credential = None
    _blob_config_key = None
    try:
        if client is not None:
            await client.close()
    finally:
        if credential is not None:
            await credential.close()


async def check_blob_container(settings: Settings) -> None:
    client = get_blob_service_client(settings)
    container_client = client.get_container_client(settings.azure_storage_container)
    await container_client.get_container_properties()


async def ensure_container_exists(settings: Settings) -> None:
    client = get_blob_service_client(settings)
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
    client = get_blob_service_client(settings)
    content_settings = ContentSettings(content_type=content_type) if content_type else None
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
    client = get_blob_service_client(settings)
    container_client = client.get_container_client(settings.azure_storage_container)
    try:
        downloader = await container_client.download_blob(blob_path)
        return await downloader.readall()
    except ResourceNotFoundError as exc:
        raise FileNotFoundError(blob_path) from exc


async def delete_blob(settings: Settings, blob_path: str) -> None:
    client = get_blob_service_client(settings)
    container_client = client.get_container_client(settings.azure_storage_container)
    try:
        await container_client.delete_blob(blob_path)
    except ResourceNotFoundError:
        pass


async def delete_blobs_by_prefix(settings: Settings, prefix: str) -> int:
    client = get_blob_service_client(settings)
    container_client = client.get_container_client(settings.azure_storage_container)
    deleted = 0
    try:
        async for blob in container_client.list_blobs(name_starts_with=prefix):
            try:
                await container_client.delete_blob(blob.name)
                deleted += 1
            except ResourceNotFoundError:
                pass
    except ResourceNotFoundError:
        pass
    return deleted


DEFAULT_BLOB_DELETE_ATTEMPTS = 3
DEFAULT_BLOB_DELETE_BACKOFF_SECONDS = 0.15


async def retry_blob_delete[T](
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int = DEFAULT_BLOB_DELETE_ATTEMPTS,
    base_delay_seconds: float = DEFAULT_BLOB_DELETE_BACKOFF_SECONDS,
) -> T:
    """Retry transient Blob Storage deletion errors with short exponential backoff."""
    total_attempts = max(1, attempts)
    for attempt in range(1, total_attempts + 1):
        try:
            return await operation()
        except Exception:
            if attempt >= total_attempts:
                raise
            await asyncio.sleep(base_delay_seconds * (2 ** (attempt - 1)))
    raise RuntimeError("Blob delete retry loop exited unexpectedly.")
