"""perf_indexes: индексы под частые запросы — без остановки записи

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-13

Индексы выбраны по замерам scripts/benchmark.py на bench-наборе (benchmarks/results.md):

- ix_audit_log_record — «история изменений брони» отбирает из журнала строки одной
  записи по паре «таблица, ключ»; без индекса журнал читается целиком.
- ix_bookings_created_at — список броней открывается «сначала новые»: страница
  ключей берётся из таблицы в порядке индекса, подробности — только для неё.

Обычный CREATE INDEX на всё время построения запрещает запись в таблицу (блокировка
SHARE). CREATE INDEX CONCURRENTLY строит индекс несколькими проходами и не мешает
ни чтению, ни записи — так можно индексировать работающую систему. Плата за это:
команда не выполняется внутри транзакции. Для неё миграция открывает блок autocommit:
транзакция миграции завершается, каждый индекс строится сам по себе, затем транзакция
открывается снова и в ней записывается номер версии.

Если работа прервётся посреди построения, останется недействительный (invalid) индекс:
повторно команда его не заменит, а номер версии не запишется. Поэтому перед построением
индекс удаляется — на чистой базе это пустая операция.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

INDEXES = {
    "ix_audit_log_record": "audit_log (table_name, row_pk)",
    "ix_bookings_created_at": "bookings (created_at)",
}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, target in INDEXES.items():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON {target}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
