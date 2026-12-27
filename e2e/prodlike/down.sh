#!/bin/sh
# Removes every container, network and volume of the prod-like stack and its generated secrets.
cd "$(dirname "$0")"
docker compose --env-file .run/compose.env -f compose.yml down -v --remove-orphans 2>/dev/null \
  || POSTGRES_PASSWORD=x VALKEY_PASSWORD=x S3_ACCESS_KEY=x S3_SECRET_KEY=x docker compose -f compose.yml down -v --remove-orphans
rm -rf .run
