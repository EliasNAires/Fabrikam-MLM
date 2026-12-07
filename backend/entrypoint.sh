#!/usr/bin/env bash
set -euo pipefail

echo "Running database migrations..."
alembic upgrade head

echo "Running idempotent account seeding..."
python -m app.services.seed

# Local Azurite packaging parity: create the blob container once when using a static
# connection string (never runs in Azure where Managed Identity + Bicep container are used).
if [ -n "${AZURE_STORAGE_CONNECTION_STRING:-}" ]; then
  echo "Ensuring local blob container exists..."
  python -c "
import asyncio
from app.adapters.blob import close_blob_client, ensure_container_exists
from app.config import get_settings

async def main() -> None:
    try:
        await ensure_container_exists(get_settings())
    finally:
        await close_blob_client()

asyncio.run(main())
"
fi

echo "Starting Uvicorn server..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --no-access-log --no-server-header
