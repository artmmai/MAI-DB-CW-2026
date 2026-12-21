"""Настройки приложения.

Все значения приходят из переменных окружения или файла .env.
Секреты в коде не хранятся: .env не попадает в git и не копируется в образ.
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

DRIVER = "postgresql+psycopg"


def build_url(user: str, password: SecretStr, host: str, port: int, database: str) -> URL:
    """URL.create кодирует специальные символы в пароле — собирать URL строкой нельзя."""
    return URL.create(
        DRIVER,
        username=user,
        password=password.get_secret_value(),
        host=host,
        port=port,
        database=database,
    )


class Settings(BaseSettings):
    """Подключение прикладной роли: приложение работает только с её правами."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    db_host: str = "localhost"
    db_port: int = 5433
    db_name: str = "airbooking"
    app_db_user: str = "app_user"
    app_db_password: SecretStr

    @property
    def db_url(self) -> URL:
        return build_url(
            self.app_db_user, self.app_db_password, self.db_host, self.db_port, self.db_name
        )


class MigratorSettings(BaseSettings):
    """Подключение роли миграций: её используют Alembic, тесты и загрузка данных."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    db_host: str = "localhost"
    db_port: int = 5433
    db_name: str = "airbooking"
    migrator_db_user: str = "migrator"
    migrator_db_password: SecretStr

    @property
    def db_url(self) -> URL:
        return build_url(
            self.migrator_db_user,
            self.migrator_db_password,
            self.db_host,
            self.db_port,
            self.db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
