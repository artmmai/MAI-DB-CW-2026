#!/usr/bin/env bash
# Создаёт роли проекта в существующем кластере (docker/postgres/init/roles.psql).
# Нужен, только если базу запустили без init-скриптов: у контейнера из docker compose
# роли появляются автоматически.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
    echo "Нет файла .env — сначала запустите scripts/create_env.sh" >&2
    exit 1
fi

# Переменные из .env нужны только этому скрипту и запущенному из него psql.
set -a
. ./.env
set +a

PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 \
    "host=127.0.0.1 port=${DB_PORT:-5433} dbname=${POSTGRES_DB:-airbooking} user=${POSTGRES_USER:-postgres}" \
    -v db_name="$POSTGRES_DB" \
    -v app_user="$APP_DB_USER" \
    -v app_password="$APP_DB_PASSWORD" \
    -v migrator="$MIGRATOR_DB_USER" \
    -v migrator_password="$MIGRATOR_DB_PASSWORD" \
    --file=docker/postgres/init/roles.psql
