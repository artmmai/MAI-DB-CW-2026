#!/usr/bin/env bash
# Создаёт .env со случайными паролями по образцу .env.example. Существующий .env не трогает.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -e .env ]; then
    echo ".env уже существует — не перезаписываю" >&2
    exit 1
fi

# Права 600: пароли читает только владелец файла
umask 077
sed \
    -e "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 16)/" \
    -e "s/^APP_DB_PASSWORD=.*/APP_DB_PASSWORD=$(openssl rand -hex 16)/" \
    -e "s/^MIGRATOR_DB_PASSWORD=.*/MIGRATOR_DB_PASSWORD=$(openssl rand -hex 16)/" \
    .env.example > .env

echo "Создан .env с правами 600"
