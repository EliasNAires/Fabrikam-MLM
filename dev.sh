#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "==> Starting local Postgres and Azurite..."
docker compose up -d --wait

echo "==> Applying database migrations..."
(
  cd backend
  uv run alembic upgrade head
)

echo "==> Generating OpenAPI schema..."
(
  cd backend
  uv run python -c "import json; from app.main import app; print(json.dumps(app.openapi(), indent=2))" > openapi.json
)

echo "==> Generating frontend API types..."
npm --prefix frontend run gen:types

echo "==> Starting FastAPI (8000) and Next.js (3000)..."
(
  cd backend
  uv run uvicorn app.main:app --reload --port 8000
) &
BACKEND_PID=$!

npm --prefix frontend run dev &
FRONTEND_PID=$!

cleanup() {
  echo ""
  echo "==> Shutting down servers..."
  kill "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null || true
  wait "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

wait "$BACKEND_PID" "$FRONTEND_PID"
