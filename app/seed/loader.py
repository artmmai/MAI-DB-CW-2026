"""Пакетная загрузка: проверка синтаксиса строки, COPY пакетами, отчёт об отказах.

Строка проходит три ступени:

1. синтаксис — схема из app.seed.schemas: поля и их типы;
2. COPY — весь пакет одной командой, пока база не откажет;
3. если пакет отвергнут — те же строки по одной, чтобы назвать виновников.

Всё выполняется в транзакции вызывающего кода. Отклонённая строка не прерывает
загрузку: она попадает в отчёт, а остальные строки доходят до базы.
"""

import csv
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from pydantic import ValidationError
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.seed.generate import Dataset
from app.seed.schemas import LOAD_ORDER, TABLES

BATCH_SIZE = 5000


@dataclass(frozen=True)
class Reject:
    table: str
    row: int  # номер строки в переданных данных, начиная с 1
    reason: str
    data: dict


@dataclass
class LoadReport:
    loaded: dict[str, int] = field(default_factory=dict)
    rejects: list[Reject] = field(default_factory=list)

    def rejected(self, table: str) -> int:
        return sum(1 for reject in self.rejects if reject.table == table)


def load_dataset(
    conn: Connection, dataset: Dataset, batch_size: int = BATCH_SIZE
) -> LoadReport:
    """Загружает все таблицы набора в порядке зависимостей и выравнивает последовательности."""
    report = LoadReport()
    for table in LOAD_ORDER:
        # Триггер журнала цены пишет исходную цену каждого нового тарифа с текущей
        # датой. Набор приносит историю цен целиком, поэтому на время загрузки
        # тарифов триггер выключен. Выключать триггеры вправе только владелец
        # таблицы — роль миграций; команда в той же транзакции, что и загрузка,
        # так что сбой возвращает триггер на место вместе с данными.
        if table == "flight_fares":
            conn.execute(
                text("ALTER TABLE flight_fares DISABLE TRIGGER flight_fares_price_log_trg")
            )
        report.loaded[table], rejects = load_table(
            conn, table, getattr(dataset, table), batch_size
        )
        if table == "flight_fares":
            conn.execute(
                text("ALTER TABLE flight_fares ENABLE TRIGGER flight_fares_price_log_trg")
            )
        report.rejects.extend(rejects)
    sync_sequences(conn)
    return report


def load_table(
    conn: Connection, table: str, rows: Iterable[dict], batch_size: int = BATCH_SIZE
) -> tuple[int, list[Reject]]:
    """Загружает строки одной таблицы. Возвращает число загруженных и список отказов."""
    schema, model = TABLES[table]
    columns = list(schema.model_fields)

    rejects: list[Reject] = []
    valid: list[tuple[int, dict]] = []
    for number, raw in enumerate(rows, start=1):
        cleaned = {key: None if value == "" else value for key, value in raw.items()}
        try:
            valid.append((number, schema.model_validate(cleaned).model_dump()))
        except ValidationError as error:
            rejects.append(Reject(table, number, _describe(error), dict(raw)))

    loaded = 0
    for start in range(0, len(valid), batch_size):
        loaded += _copy_or_insert(conn, table, columns, valid[start : start + batch_size], rejects)
    rejects.sort(key=lambda reject: reject.row)  # отчёт читают рядом с файлом — по порядку строк
    return loaded, rejects


def sync_sequences(conn: Connection) -> None:
    """Строки приходят с явными ключами: сдвигаем последовательности за максимум.

    Иначе первый INSERT с автоматическим ключом столкнётся с существующим значением.
    """
    for _, model in TABLES.values():
        table = model.__tablename__
        column = next(iter(model.__table__.primary_key.columns)).name
        conn.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{table}', '{column}'), "
                f"coalesce(max({column}), 0) + 1, false) FROM {table}"
            )
        )


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def write_rejects(report: LoadReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target)
        writer.writerow(["table", "row", "reason", "data"])
        for reject in report.rejects:
            writer.writerow(
                [
                    reject.table,
                    reject.row,
                    reject.reason,
                    json.dumps(reject.data, ensure_ascii=False, default=str),
                ]
            )


def _copy_or_insert(
    conn: Connection,
    table: str,
    columns: list[str],
    batch: list[tuple[int, dict]],
    rejects: list[Reject],
) -> int:
    try:
        with conn.begin_nested():
            cursor = conn.connection.dbapi_connection.cursor()
            with cursor, cursor.copy(
                f"COPY {TABLES[table][1].__tablename__} ({', '.join(columns)}) FROM STDIN"
            ) as copy:
                for _, row in batch:
                    copy.write_row(tuple(row[column] for column in columns))
        return len(batch)
    except psycopg.Error:
        # Пакет отвергнут целиком: повторяем по одной строке, чтобы назвать виновников.
        return _insert_one_by_one(conn, table, columns, batch, rejects)


def _insert_one_by_one(
    conn: Connection,
    table: str,
    columns: list[str],
    batch: list[tuple[int, dict]],
    rejects: list[Reject],
) -> int:
    # Ключи объявлены GENERATED ALWAYS: явное значение принимается только
    # с OVERRIDING SYSTEM VALUE.
    placeholders = ", ".join(f":{column}" for column in columns)
    statement = text(
        f"INSERT INTO {TABLES[table][1].__tablename__} ({', '.join(columns)})"
        f" OVERRIDING SYSTEM VALUE VALUES ({placeholders})"
    )
    loaded = 0
    for number, row in batch:
        try:
            with conn.begin_nested():
                conn.execute(statement, row)
            loaded += 1
        except DBAPIError as error:
            rejects.append(Reject(table, number, _database_reason(error), row))
    return loaded


def _describe(error: ValidationError) -> str:
    first = error.errors()[0]
    location = ".".join(str(part) for part in first["loc"])
    return f"{location}: {first['msg']}"


def _database_reason(error: DBAPIError) -> str:
    diagnostic = error.orig.diag
    name = diagnostic.constraint_name or diagnostic.column_name
    return f"{diagnostic.message_primary} ({name})" if name else diagnostic.message_primary
