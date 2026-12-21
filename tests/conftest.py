"""Фикстуры: чистая база для каждого теста.

Шаблон (airbooking_test_template) создаётся один раз за прогон: пустая база, к которой
применены все миграции. Каждый тест получает её копию (CREATE DATABASE … TEMPLATE) и
работает с готовой схемой, ничего не оставляя после себя.
"""

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_engine
from app.main import app
from app.settings import MigratorSettings, Settings
from builders import World, build_world
from dbkit import PROJECT_ROOT, TEMPLATE_DB, create_database, drop_database, upgrade


def test_database_name() -> str:
    return f"test_{uuid.uuid4().hex}"


@pytest.fixture(scope="session")
def migrator() -> MigratorSettings:
    return MigratorSettings()


@pytest.fixture(scope="session")
def app_settings() -> Settings:
    return Settings()


@pytest.fixture(scope="session")
def admin_engine(migrator: MigratorSettings) -> Iterator[Engine]:
    """Роль миграций в служебной базе postgres: создаёт и удаляет тестовые базы."""
    engine = create_engine(
        migrator.db_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def template_db(admin_engine: Engine, migrator: MigratorSettings) -> Iterator[str]:
    """Шаблон со схемой head: миграции применяются к пустой базе один раз за прогон."""
    drop_database(admin_engine, TEMPLATE_DB)  # мог остаться от прерванного прогона
    create_database(admin_engine, TEMPLATE_DB)
    engine = create_engine(migrator.db_url.set(database=TEMPLATE_DB), poolclass=NullPool)
    upgrade(engine, "head")
    engine.dispose()
    yield TEMPLATE_DB
    drop_database(admin_engine, TEMPLATE_DB)


@pytest.fixture
def db_name(admin_engine: Engine, template_db: str) -> Iterator[str]:
    """Копия шаблона: тест получает базу с готовой схемой и без данных."""
    name = test_database_name()
    create_database(admin_engine, name, template=template_db)
    yield name
    drop_database(admin_engine, name)


@pytest.fixture
def empty_engine(admin_engine: Engine, migrator: MigratorSettings) -> Iterator[Engine]:
    """Пустая база: тест сам доводит её миграциями до нужной ревизии."""
    name = test_database_name()
    create_database(admin_engine, name)
    engine = create_engine(migrator.db_url.set(database=name), poolclass=NullPool)
    yield engine
    engine.dispose()
    drop_database(admin_engine, name)


@pytest.fixture
def mig_engine(migrator: MigratorSettings, db_name: str) -> Iterator[Engine]:
    """Подключение роли миграций: владелец схемы, может всё."""
    engine = create_engine(migrator.db_url.set(database=db_name), poolclass=NullPool)
    yield engine
    engine.dispose()


@pytest.fixture
def app_engine(app_settings: Settings, db_name: str) -> Iterator[Engine]:
    """Подключение прикладной роли: только права, выданные миграцией 0003."""
    settings = app_settings.model_copy(update={"db_name": db_name})
    engine = create_engine(settings.db_url, poolclass=NullPool)
    yield engine
    engine.dispose()


@pytest.fixture
def scratch_dir() -> Iterator[Path]:
    """Каталог временных файлов теста: внутри проекта (var/), удаляется после теста."""
    path = PROJECT_ROOT / "var" / f"test-{uuid.uuid4().hex}"
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path)


@pytest.fixture
def world(mig_engine: Engine) -> World:
    return build_world(mig_engine)


@pytest.fixture
def api(app_engine: Engine) -> Iterator[TestClient]:
    """Приложение, подключённое к базе теста от прикладной роли."""
    app.dependency_overrides[get_engine] = lambda: app_engine
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
