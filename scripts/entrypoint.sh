#!/bin/sh
set -e

# Production runs both as a separate one-off step and sets these to false
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    echo "Applying database migrations with Alembic..."
    alembic upgrade head
fi

# Colombian departments and municipalities, plus initial fixtures if empty
if [ "${RUN_SEED:-true}" = "true" ]; then
    echo "Ensuring Colombian geographic data is loaded..."
    python -m seed
fi

# Hand off execution to the container CMD
exec "$@"
