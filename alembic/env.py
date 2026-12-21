"""Alembic: подключение к базе и сравнение схемы с моделями SQLAlchemy.

Адрес базы берётся из .env (роль миграций). Тесты передают готовое подключение
через config.attributes["connection"].
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, create_engine
from sqlalchemy.pool import NullPool

from app.db.models import Base
from app.settings import MigratorSettings

# Любой DDL берёт блокировку ACCESS EXCLUSIVE. Ждём её не дольше 5 секунд: иначе миграция
# может встать в очередь за долгим запросом и закрыть таблицу для всех. Настройка задаётся
# параметром libpq: действует весь сеанс, в том числе внутри autocommit-блоков, и исчезает
# вместе с ним. Выполнять её командой SET нельзя: та откроет транзакцию раньше Alembic.
LOCK_TIMEOUT_MS = 5000

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    """Служебную таблицу самой Alembic из сравнения исключаем."""
    return not (type_ == "table" and name == "alembic_version")


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
        # Каждая миграция фиксируется отдельно: сбой в одной не отменяет предыдущие,
        # а записанная версия базы всегда соответствует реально применённой схеме.
        transaction_per_migration=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        run_migrations(connection)
        return

    engine = create_engine(
        MigratorSettings().db_url,
        poolclass=NullPool,
        connect_args={"options": f"-c lock_timeout={LOCK_TIMEOUT_MS}"},
    )
    with engine.connect() as conn:
        run_migrations(conn)
    engine.dispose()


def run_migrations_offline() -> None:
    """Режим --sql: миграции с autocommit-блоками (0002) в нём не работают."""
    url = MigratorSettings().db_url
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_name="postgresql",
    )

    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
