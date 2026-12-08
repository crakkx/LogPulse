#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "Starting LogPulse locally (SQLite fallback if Postgres not running, inline background tasks if Redis not running)..."
export DATABASE_URL="${DATABASE_URL:-sqlite:///${ROOT_DIR}/data/logpulse_local.db}"
export DATA_DIR="${DATA_DIR:-${ROOT_DIR}/data}"
export TASK_EXECUTION_MODE="${TASK_EXECUTION_MODE:-auto}"

(
  cd backend
  alembic upgrade head
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
) &
BACKEND_PID=$!

(
  cd frontend
  npm run dev
) &
FRONTEND_PID=$!

trap "kill $BACKEND_PID $FRONTEND_PID 2>/dev/null || true" EXIT
wait
