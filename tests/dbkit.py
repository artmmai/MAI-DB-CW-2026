"""Тестовые базы: создание, миграции до нужной ревизии, чтение ошибок СУБД."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db import bootstrap

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HEAD = "0004"
TEMPLATE_DB = "airbooking_test_template"


def alembic_config() -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    return config


def upgrade(engine: Engine, revision: str = "head") -> None:
    """Применяет миграции так же, как `alembic upgrade`, но к базе теста."""
    with engine.connect() as connection:
        config = alembic_config()
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


def downgrade(engine: Engine, revision: str) -> None:
    with engine.connect() as connection:
        config = alembic_config()
        config.attributes["connection"] = connection
        command.downgrade(config, revision)


def create_database(engine: Engine, name: str, template: str | None = None) -> None:
    """CREATE DATABASE нельзя выполнить в транзакции: engine должен быть в AUTOCOMMIT."""
    suffix = f' TEMPLATE "{template}"' if template else ""
    with engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"{suffix}'))


def drop_database(engine: Engine, name: str) -> None:
    """Удаляет тестовую базу той же командой, что и демонстрационные скрипты."""
    bootstrap.drop_database(engine.url, name)


def constraint_name(error: IntegrityError) -> str | None:
    """Имя ограничения, которое нарушил запрос: по нему API объясняет причину отказа."""
    return error.orig.diag.constraint_name


def sqlstate(error: DBAPIError) -> str | None:
    """Код SQLSTATE: функции сообщают о бизнес-отказах собственными кодами."""
    return error.orig.sqlstate
