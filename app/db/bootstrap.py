"""Служебные операции с базой: создать базу, применить и откатить миграции.

Ими пользуются загрузка данных и замеры — всё, что работает от роли миграций.
"""

import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOCK_TIMEOUT_MS = 5000  # почему параметром libpq, а не командой SET — в alembic/env.py
DROP_ATTEMPTS, DROP_PAUSE = 10, 0.2  # секунд между попытками удалить занятую базу


def migrate(url: URL, revision: str = "head") -> None:
    """Применяет миграции так же, как `alembic upgrade`, но к указанной базе."""
    _run(url, command.upgrade, revision)


def downgrade(url: URL, revision: str) -> None:
    """Откатывает миграции так же, как `alembic downgrade`, но к указанной базе."""
    _run(url, command.downgrade, revision)


def current_revision(url: URL) -> str | None:
    """Версия схемы базы; None, если миграции к ней ещё не применялись."""
    engine = create_engine(url, poolclass=NullPool)
    with engine.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).one_or_none()
    engine.dispose()
    return None if version is None else version.version_num


def ensure_database(admin_url: URL, name: str) -> None:
    """Создаёт базу, если её нет. Владельцем становится роль, выполняющая команду."""
    engine = _admin_engine(admin_url)
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
        ).first()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    engine.dispose()


def drop_database(admin_url: URL, name: str) -> None:
    """Удаляет базу, отключив её клиентов: временные базы не должны оставлять следов.

    WITH (FORCE) отключает только процессы своей роли. Чужие — например, autovacuum,
    который работает от суперпользователя и может чистить базу в этот момент, — роль
    миграций завершить не вправе. Такой процесс заканчивает сам, поэтому отказ
    повторяется с паузой.
    """
    engine = _admin_engine(admin_url)
    try:
        with engine.connect() as conn:
            for attempt in range(DROP_ATTEMPTS):
                try:
                    conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
                    return
                except DBAPIError as error:
                    if error.orig.sqlstate != "42501" or attempt == DROP_ATTEMPTS - 1:
                        raise
                    time.sleep(DROP_PAUSE)
    finally:
        engine.dispose()


def _run(url: URL, operation, revision: str) -> None:
    """Выполняет команду Alembic над базой, подключение ей передаём снаружи."""
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={"options": f"-c lock_timeout={LOCK_TIMEOUT_MS}"},
    )
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        operation(config, revision)
    engine.dispose()


def _admin_engine(admin_url: URL) -> Engine:
    """Подключение к служебной базе postgres: в ней создаются и удаляются базы."""
    return create_engine(
        admin_url.set(database="postgres"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
