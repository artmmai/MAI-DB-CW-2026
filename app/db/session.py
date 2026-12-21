"""Движок SQLAlchemy для прикладной роли и транзакция одной операции."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.exc import DBAPIError

from app.db.errors import translate
from app.settings import get_settings


def make_engine() -> Engine:
    """pool_pre_ping проверяет соединение перед выдачей из пула: обрыв связи не ломает запрос."""
    return create_engine(get_settings().db_url, pool_pre_ping=True, pool_size=5, max_overflow=5)


@contextmanager
def unit_of_work(engine: Engine) -> Iterator[Connection]:
    """Транзакция одной операции: COMMIT при выходе, ROLLBACK при исключении.

    Отказ базы с известным кодом превращается в DomainError — его приложение
    возвращает клиенту. Неизвестный код остаётся исключением: это ошибка сервера.
    """
    with engine.begin() as conn:
        try:
            yield conn
        except DBAPIError as error:
            if domain := translate(error):
                raise domain from error
            raise
