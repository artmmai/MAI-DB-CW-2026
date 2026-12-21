"""Операции над строками: справочники, расписание, страницы списков.

Правила значений остаются в базе: сервис лишь передаёт данные и переводит её отказы.
"""

from sqlalchemy import Column, Select, Table, delete, func, insert, select, update
from sqlalchemy.engine import Engine

from app.db.session import unit_of_work


def key(table: Table) -> Column:
    """Суррогатный ключ таблицы: у всех таблиц проекта он один."""
    return next(iter(table.primary_key.columns))


def list_rows(engine: Engine, table: Table) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(select(table).order_by(key(table))).all()
    return [dict(row._mapping) for row in rows]


def get_row(engine: Engine, table: Table, row_id: int) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(select(table).where(key(table) == row_id)).one_or_none()
    return dict(row._mapping) if row is not None else None


def insert_row(engine: Engine, table: Table, values: dict) -> dict:
    with unit_of_work(engine) as conn:
        row = conn.execute(insert(table).values(values).returning(table)).one()
    return dict(row._mapping)


def update_row(engine: Engine, table: Table, row_id: int, changes: dict) -> dict | None:
    """Обновляет переданные столбцы. Возвращает None, если строки нет."""
    if not changes:
        return get_row(engine, table, row_id)
    with unit_of_work(engine) as conn:
        row = conn.execute(
            update(table).where(key(table) == row_id).values(changes).returning(table)
        ).one_or_none()
    return dict(row._mapping) if row is not None else None


def delete_row(engine: Engine, table: Table, row_id: int) -> bool:
    with unit_of_work(engine) as conn:
        gone = conn.execute(
            delete(table).where(key(table) == row_id).returning(key(table))
        ).one_or_none()
    return gone is not None


def page_rows(engine: Engine, query: Select, page: int, limit: int) -> tuple[list[dict], int]:
    """Страница отсортированного запроса и общее число строк под теми же условиями."""
    with engine.connect() as conn:
        total = conn.execute(
            select(func.count()).select_from(query.order_by(None).subquery())
        ).scalar_one()
        rows = conn.execute(query.offset((page - 1) * limit).limit(limit)).mappings().all()
    return [dict(row) for row in rows], total
