#!/bin/sh
set -e

# Production runs both as a separate one-off step and sets these to false.
# Only an explicit "no" skips a step: a typo must not leave the schema behind.
enabled() {
    case "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" in
        false | 0 | no | off) return 1 ;;
        *) return 0 ;;
    esac
}

if enabled "${RUN_MIGRATIONS:-true}"; then
    echo "Applying database migrations with Alembic..."
    alembic upgrade head
fi

# Colombian departments and municipalities, plus initial fixtures if empty
if enabled "${RUN_SEED:-true}"; then
    echo "Ensuring Colombian geographic data is loaded..."
    python -m seed
fi

# Hand off execution to the container CMD
exec "$@"
