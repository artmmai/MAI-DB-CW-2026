#!/usr/bin/env bash
# Выполняется один раз — при первой инициализации контейнера PostgreSQL.
# Пароли передаются в roles.psql переменными psql, а не сборкой SQL из строк.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v db_name="$POSTGRES_DB" \
    -v app_user="$APP_DB_USER" \
    -v app_password="$APP_DB_PASSWORD" \
    -v migrator="$MIGRATOR_DB_USER" \
    -v migrator_password="$MIGRATOR_DB_PASSWORD" \
    --file=/docker-entrypoint-initdb.d/roles.psql
