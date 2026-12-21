"""Загрузка данных и контракт API.

    python -m app.cli seed demo [--seed N] [--clean]
    python -m app.cli seed bench [--seed N] [--scale X]
    python -m app.cli load <таблица> <файл.csv>
    python -m app.cli openapi [--out файл]

Команда работает от роли миграций: загрузка пишет во все таблицы, чего прикладная
роль делать не может. Отклонённые строки попадают в var/rejects-<время>.csv,
а команда завершается с кодом 1.
"""

import argparse
import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, create_engine, text

from app.db.bootstrap import ensure_database, migrate
from app.seed.generate import DEFAULT_SEED, generate_bench, generate_demo
from app.seed.loader import (
    LoadReport,
    load_dataset,
    load_table,
    read_csv,
    sync_sequences,
    write_rejects,
)
from app.seed.schemas import TABLES
from app.settings import MigratorSettings

BENCH_DATABASE = "airbooking_bench"
REJECTS_DIR = Path("var")


def seed(
    dataset: str, seed_value: int = DEFAULT_SEED, scale: float = 1.0, clean: bool = False
) -> int:
    """Генерирует набор и загружает его. Возвращает код выхода для оболочки."""
    settings = MigratorSettings()
    if dataset == "bench":
        ensure_database(settings.db_url, BENCH_DATABASE)
        url = settings.db_url.set(database=BENCH_DATABASE)
        migrate(url)
        data = generate_bench(seed_value, scale)
    else:
        url = settings.db_url
        data = generate_demo(seed_value)

    engine = create_engine(url)
    with engine.begin() as conn:
        existing = conn.execute(text("SELECT count(*) FROM bookings")).scalar_one()
        if existing and not clean:
            # Набор мог быть загружен раньше, чем аналитику стали пересчитывать при загрузке.
            refresh_analytics(conn)
            print(f"Данные уже загружены ({existing} броней). Для повторной загрузки: --clean.")
            return 0
        if clean:
            truncate(conn)
        report = load_dataset(conn, data)
        refresh_analytics(conn)
    engine.dispose()
    return _print_report(f"seed {dataset}", report)


def load_csv(table: str, path: Path) -> int:
    engine = create_engine(MigratorSettings().db_url)
    with engine.begin() as conn:
        loaded, rejects = load_table(conn, table, read_csv(path))
        sync_sequences(conn)
        refresh_analytics(conn)
    engine.dispose()
    return _print_report(f"load {table} {path}", LoadReport({table: loaded}, rejects))


def truncate(conn: Connection) -> None:
    tables = ", ".join(model.__tablename__ for _, model in TABLES.values())
    conn.execute(text(f"TRUNCATE {tables}, audit_log RESTART IDENTITY"))


def refresh_analytics(conn: Connection) -> None:
    """Пересчитывает mv_route_revenue: отчёт «Топ маршрутов» читает только его,
    поэтому после загрузки данных он должен быть готов без ручного обновления."""
    conn.execute(text("SELECT refresh_analytics()"))


def write_openapi(path: Path) -> int:
    """Контракт API в файл: его читает документация, а тест следит за актуальностью."""
    from app.main import app  # импорт здесь: остальным командам FastAPI не нужен

    path.parent.mkdir(parents=True, exist_ok=True)
    contract = json.dumps(app.openapi(), ensure_ascii=False, indent=2)
    path.write_text(contract + "\n", encoding="utf-8")
    print(f"Контракт API записан в {path}")
    return 0


def _print_report(title: str, report: LoadReport) -> int:
    rejected = len(report.rejects)
    print(f"{title}: загружено {sum(report.loaded.values())}, отклонено {rejected}")
    for table, loaded in report.loaded.items():
        line = f"  {table:<18} {loaded:>7}"
        if count := report.rejected(table):
            line += f"   отклонено {count}"
        print(line)
    if rejected:
        path = REJECTS_DIR / f"rejects-{datetime.now():%Y%m%d-%H%M%S}.csv"
        write_rejects(report, path)
        print(f"  Отклонённые строки записаны в {path}")
    return 1 if rejected else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli", description="Загрузка данных в базу.")
    commands = parser.add_subparsers(dest="command", required=True)

    seeding = commands.add_parser("seed", help="сгенерировать и загрузить набор данных")
    seeding.add_argument("dataset", choices=("demo", "bench"))
    seeding.add_argument("--seed", type=int, default=DEFAULT_SEED, help="seed генератора")
    seeding.add_argument("--scale", type=float, default=1.0, help="масштаб набора bench")
    seeding.add_argument("--clean", action="store_true", help="очистить таблицы перед загрузкой")

    loading = commands.add_parser("load", help="загрузить CSV-файл в одну таблицу")
    loading.add_argument("table", choices=tuple(TABLES))
    loading.add_argument("csv_file", type=Path)

    contract = commands.add_parser("openapi", help="записать контракт API в файл")
    contract.add_argument("--out", type=Path, default=Path("docs/openapi.json"))

    args = parser.parse_args(argv)
    if args.command == "seed":
        return seed(args.dataset, args.seed, args.scale, args.clean)
    if args.command == "openapi":
        return write_openapi(args.out)
    return load_csv(args.table, args.csv_file)


if __name__ == "__main__":
    raise SystemExit(main())
