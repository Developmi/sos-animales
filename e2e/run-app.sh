#!/bin/sh
# Starts the app for the e2e suite on :8100, against the sos_e2e database.
set -e
cd "$(dirname "$0")/.."
set -a; . e2e/env.e2e; set +a
uv run alembic upgrade head
uv run python -m seed
exec uv run uvicorn app.main:app --host 127.0.0.1 --port 8100
