"""Замеры производительности на bench-базе: до индексов миграции 0004 и после.

    uv run python scripts/benchmark.py [--clients 4] [--window 3] [--repetitions 2] [--plans]

База airbooking_bench должна быть загружена командой `python -m app.cli seed bench`.
Скрипт откатывает её к версии 0003 (индексов ещё нет), замеряет чтение, применяет
миграцию 0004 и замеряет чтение снова; затем так же — в обеих версиях — цену записи.
База остаётся на версии 0004, поэтому повторный запуск снова начинается с отката.
Данные набора не меняются: пробные вставки и обновления откатываются.

Для каждого запроса снимается два замера:

- план — EXPLAIN (ANALYZE, BUFFERS) каждого оператора, который выполняет приложение.
  SQL не повторяется здесь вручную: скрипт перехватывает оператор и его параметры
  у настоящего вызова сервиса; берётся медиана нескольких выполнений;
- нагрузка — заданное число клиентов по очереди вызывают тот же сервис заданное
  число секунд; считаются задержки p50 и p95 и пропускная способность.

Чтение замеряется поочерёдно — до, после, до, после, — чтобы нагрев процессора и
фоновая нагрузка доставались обеим фазам поровну; задержки копятся по всем повторам.

Порядок замеров важен. Проба записи оставляет после себя мёртвые кортежи, а они
меняют планы и привлекают autovacuum, — поэтому запись замеряется после всех чтений,
а после каждого её раунда таблицы очищаются командой VACUUM ANALYZE. Она же приводит
базу в исходное состояние перед первым замером. Итог замеров — benchmarks/results.md.
"""

import argparse
import logging
import re
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from statistics import median

from sqlalchemy import URL, Engine, create_engine, event, func, insert, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # запуск файлом, а не модулем

from app.cli import BENCH_DATABASE
from app.db.bootstrap import current_revision, downgrade, migrate
from app.db.models import Booking
from app.schemas.bookings import BookingFilter
from app.seed.generate import default_as_of
from app.services import bookings, reports
from app.services.catalogs import page_rows
from app.settings import MigratorSettings, Settings

BASE_REVISION, INDEXED_REVISION = "0003", "0004"
PAST_DAYS = 45  # bench-набор: вылеты от as_of − 45 до as_of + 75 суток
PHASES = (("до", BASE_REVISION), ("после", INDEXED_REVISION))
EXPLAIN_ROUNDS = 5  # выполнений EXPLAIN на оператор: берётся медиана
FIRST_PROBE_CODE = 900000  # коды пробных броней: 900000, 900001, …
# Что стоит в операторе до первого слова: ведущие пробелы и строки-комментарии.
LEADING_COMMENTS = re.compile(r"(?:\s*--[^\n]*\n)*\s*")
BOOKINGS = Booking.__table__  # столбцы таблицы: сервисы и замеры работают через Core, без ORM
WRITES = {"insert": "Вставка брони", "update": "Смена статуса брони"}
WRITTEN_TABLES = "bookings, audit_log"  # что оставляет после себя проба записи
NEW_INDEXES = ("ix_audit_log_record", "ix_bookings_created_at")  # как в миграции 0004


@dataclass(frozen=True)
class Probe:
    """Запрос под замером: название и вызов приложения, который его выполняет."""

    key: str
    title: str
    call: Callable[[Engine], object]


@dataclass(frozen=True)
class Plan:
    """План одного оператора: текст EXPLAIN (ANALYZE, BUFFERS) и сам оператор."""

    sql: str
    text: str

    @property
    def ms(self) -> float:
        found = re.search(r"Execution Time: ([\d.]+) ms", self.text)
        return float(found[1]) if found else 0.0

    @property
    def buffers(self) -> tuple[int, int]:
        """Страницы всей команды: найденные в кэше и прочитанные с диска."""
        # После плана идёт раздел Planning со своей строкой Buffers — это чтение каталога
        # при планировании, к выполнению оно не относится.
        execution = self.text.split("\nPlanning:", 1)[0]
        # Корневой узел напечатан первым; его строка Buffers учитывает все дочерние узлы.
        root = re.search(r"Buffers: (.*)", execution)
        return _shared(root[1]) if root else (0, 0)


@dataclass
class Measurement:
    """Замер одного запроса в одной фазе: планы операторов и задержки под нагрузкой."""

    probe: Probe
    plans: list[Plan]
    latencies: list[float]
    seconds: float

    @property
    def ms(self) -> float:
        """Время выполнения всех операторов запроса — по планам."""
        return sum(plan.ms for plan in self.plans)

    @property
    def buffers(self) -> tuple[int, int]:
        hits = sum(plan.buffers[0] for plan in self.plans)
        reads = sum(plan.buffers[1] for plan in self.plans)
        return hits, reads

    @property
    def p50(self) -> float:
        return _percentile(self.latencies, 0.5)

    @property
    def p95(self) -> float:
        return _percentile(self.latencies, 0.95)

    @property
    def per_second(self) -> float:
        return len(self.latencies) / self.seconds


@dataclass(frozen=True)
class Price:
    """Цена операции записи по раундам, мс на 1000 строк: медиана и децили 10 % – 90 %,
    то есть диапазон, в который попало 80 % раундов."""

    median: float
    low: float
    high: float


@dataclass
class Phase:
    """Замеры одной фазы: все запросы и цена записи при одной версии схемы."""

    revision: str
    queries: dict[str, Measurement]
    writes: dict[str, Price] = field(default_factory=dict)

    def extend(self, sample: dict[str, Measurement]) -> None:
        """Добавляет повтор замера тех же запросов: задержки копятся по всем повторам,
        планы остаются от первого — они от фонового шума не зависят."""
        for key, measurement in sample.items():
            own = self.queries[key]
            own.latencies = sorted(own.latencies + measurement.latencies)
            own.seconds += measurement.seconds


# ===== Что замеряется =====


def pick_parameters(engine: Engine) -> dict:
    """Параметры запросов берутся из самого набора: маршрут и дата, где больше всего
    тарифов; пассажир с наибольшим числом билетов; последняя созданная бронь."""
    since = default_as_of()
    with engine.connect() as conn:
        departure, arrival, day = conn.execute(
            text(
                "SELECT dep.iata_code, arr.iata_code, min(f.departure_time)::date"
                "  FROM flights f"
                "  JOIN flight_fares ff ON ff.flight_id = f.flight_id"
                "  JOIN airports dep ON dep.airport_id = f.departure_airport_id"
                "  JOIN airports arr ON arr.airport_id = f.arrival_airport_id"
                " WHERE f.departure_time > :since"
                " GROUP BY dep.iata_code, arr.iata_code, f.departure_time::date"
                " ORDER BY count(*) DESC, dep.iata_code, arr.iata_code, 3"
                " LIMIT 1"
            ),
            {"since": since},
        ).one()
        passport = conn.execute(
            text(
                "SELECT p.passport_number FROM passengers p"
                "  JOIN tickets t ON t.passenger_id = p.passenger_id"
                " GROUP BY p.passport_number"
                " ORDER BY count(*) DESC, p.passport_number"
                " LIMIT 1"
            )
        ).scalar_one()
        code = conn.execute(
            text(
                "SELECT booking_code FROM bookings ORDER BY created_at DESC, booking_id DESC"
                " LIMIT 1"
            )
        ).scalar_one()
    return {
        "route": {
            "departure_iata": departure,
            "arrival_iata": arrival,
            "date": day.isoformat(),
        },
        "passport": passport,
        "period": {
            "date_from": (since - timedelta(days=PAST_DAYS)).date().isoformat(),
            "date_to": (since - timedelta(days=1)).date().isoformat(),
        },
        "code": code,
    }


def build_probes(parameters: dict) -> list[Probe]:
    route, passport, period, code = (
        parameters["route"],
        parameters["passport"],
        parameters["period"],
        parameters["code"],
    )
    return [
        Probe(
            "flight_search",
            "Поиск рейсов по маршруту и дате",
            lambda engine: reports.rows(engine, "flight_search", route),
        ),
        Probe(
            "passenger_history",
            "История билетов пассажира",
            lambda engine: reports.rows(
                engine, "passenger_history", {"passport_number": passport}
            ),
        ),
        Probe(
            "revenue",
            "Выручка за период",
            lambda engine: reports.rows(engine, "revenue_running_total", period),
        ),
        Probe(
            "bookings_page",
            "Страница списка броней",
            lambda engine: bookings.find(engine, BookingFilter()),
        ),
        Probe(
            "bookings_page_whole_view",
            "Страница списка броней — запрос до оптимизации",
            whole_view_page,
        ),
        Probe(
            "booking_history",
            "История изменений брони по журналу",
            lambda engine: bookings.history(engine, code),
        ),
    ]


def whole_view_page(engine: Engine) -> tuple[list[dict], int]:
    """Список броней так, как он читался до оптимизации: представление целиком,
    а сортировка и страница — уже поверх него. Оставлен для сравнения."""
    summary = bookings.SUMMARY
    query = select(summary).order_by(summary.c.created_at.desc(), summary.c.booking_id)
    return page_rows(engine, query, page=1, limit=20)


# ===== Как замеряется =====


def measure_reads(
    engine: Engine, probes: list[Probe], clients: int, seconds: float
) -> dict[str, Measurement]:
    """Для каждого запроса — планы операторов и задержки под нагрузкой."""
    return {
        probe.key: Measurement(
            probe=probe,
            plans=explain_all(engine, probe.call),
            latencies=under_load(engine, probe.call, clients, seconds),
            seconds=seconds,
        )
        for probe in probes
    }


def write_cost(owner: Engine, rows: int, rounds: int) -> dict[str, Price]:
    """Цена операции записи по раундам: миллисекунды на 1000 строк при вставке брони
    и смене её статуса.

    Обе операции пишет и триггер аудита — строка в audit_log на каждую изменённую
    строку, поэтому в замер входит цена индексов обеих таблиц. Каждый раунд
    откатывается; строку обновления находят по ключам, чтобы не задевать мёртвые
    кортежи предыдущих раундов.
    """
    samples: dict[str, list[float]] = {operation: [] for operation in WRITES}
    for _ in range(rounds):
        with owner.connect() as conn:
            with conn.begin() as tx:
                top = conn.execute(select(func.max(BOOKINGS.c.booking_id))).scalar_one()
                codes = [
                    {"booking_code": f"{FIRST_PROBE_CODE + number:06d}", "status": "pending"}
                    for number in range(rows)
                ]
                started = time.perf_counter()
                conn.execute(insert(BOOKINGS), codes)
                samples["insert"].append(time.perf_counter() - started)
                fresh = select(BOOKINGS.c.booking_id).where(BOOKINGS.c.booking_id > top)
                ids = conn.execute(fresh).scalars().all()
                started = time.perf_counter()
                conn.execute(
                    update(BOOKINGS).where(BOOKINGS.c.booking_id.in_(ids)).values(status="paid")
                )
                samples["update"].append(time.perf_counter() - started)
                tx.rollback()
        clean(owner, WRITTEN_TABLES)  # следующий раунд начинается с того же состояния таблиц
    per_thousand = 1_000_000 / rows
    return {
        operation: Price(
            median(timings) * per_thousand,
            _percentile(sorted(timings), 0.1) * per_thousand,
            _percentile(sorted(timings), 0.9) * per_thousand,
        )
        for operation, timings in samples.items()
    }


def clean(owner: Engine, tables: str | None = None) -> None:
    """Приводит таблицы в исходное состояние: убирает мёртвые кортежи пробы записи и
    обновляет статистику планировщика. Без списка — вся база. VACUUM нельзя выполнить
    в транзакции, поэтому подключение работает в autocommit."""
    with owner.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(f"VACUUM (ANALYZE) {tables}" if tables else "VACUUM (ANALYZE)")


def is_read(statement: str) -> bool:
    """Оператор читает данные: SELECT или WITH после ведущих пробелов и строк-комментариев.

    Файлы sql/queries открываются комментарием, а многострочный SQL в сервисах —
    с перевода строки; и то и другое не должно мешать узнать запрос.
    """
    rest = LEADING_COMMENTS.sub("", statement, count=1).upper()
    return rest.startswith(("SELECT", "WITH"))


@contextmanager
def captured(engine: Engine) -> Iterator[list[tuple[str, object]]]:
    """Операторы SELECT, которые приложение выполнит внутри блока, — с параметрами."""
    seen: list[tuple[str, object]] = []

    def before_execute(conn, cursor, statement, parameters, context, executemany) -> None:
        if is_read(statement):
            seen.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", before_execute)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", before_execute)


def explain_all(engine: Engine, call: Callable[[Engine], object]) -> list[Plan]:
    """План каждого оператора вызова — с теми же параметрами, что были у приложения."""
    call(engine)  # разогрев: кэш и подготовленные операторы те же, что при обычной работе
    with captured(engine) as seen:
        call(engine)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        cursor = conn.connection.dbapi_connection.cursor()
        try:
            return [median_plan(cursor, statement, parameters) for statement, parameters in seen]
        finally:
            cursor.close()


def median_plan(cursor, statement: str, parameters) -> Plan:
    runs = []
    for _ in range(EXPLAIN_ROUNDS):
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS) " + statement, parameters)
        runs.append(Plan(sql=statement, text="\n".join(line for (line,) in cursor.fetchall())))
    return sorted(runs, key=lambda plan: plan.ms)[len(runs) // 2]


def under_load(
    engine: Engine, call: Callable[[Engine], object], clients: int, seconds: float
) -> list[float]:
    """Задержки вызова в миллисекундах, по возрастанию: clients клиентов работают
    seconds секунд, каждый — в своём потоке и со своим подключением из пула."""
    deadline = time.perf_counter() + seconds

    def worker() -> list[float]:
        seen = []
        while time.perf_counter() < deadline:
            started = time.perf_counter()
            call(engine)
            seen.append((time.perf_counter() - started) * 1000)
        return seen

    with ThreadPoolExecutor(max_workers=clients) as pool:
        parts = list(pool.map(lambda _: worker(), range(clients)))
    return sorted(latency for part in parts for latency in part)


def _shared(buffers: str) -> tuple[int, int]:
    """Страницы общего буферного пула: найденные в кэше и прочитанные с диска.

    Строка Buffers делится на секции, например «shared hit=10 read=3 temp read=5»:
    чтения временных файлов — другая секция, к таблицам и индексам они не относятся.
    """
    section = re.search(r"shared((?: \w+=\d+)+)", buffers)
    counters = dict(re.findall(r"(\w+)=(\d+)", section[1])) if section else {}
    return int(counters.get("hit", 0)), int(counters.get("read", 0))


def _percentile(values: list[float], share: float) -> float:
    return values[min(len(values) - 1, int(len(values) * share))] if values else float("nan")


# ===== Ход замера и отчёт =====


def quiet_alembic() -> None:
    """Alembic пишет в лог каждую миграцию; в выводе замеров это шум."""
    logging.getLogger("alembic").addFilter(lambda record: False)


def move(admin_url: URL, revision: str) -> None:
    """Приводит схему базы к версии revision — миграцией вперёд или откатом."""
    if current_revision(admin_url) != revision:
        (migrate if revision == INDEXED_REVISION else downgrade)(admin_url, revision)


def run(
    admin_url: URL,
    app_url: URL,
    clients: int = 4,
    window: float = 3.0,
    repetitions: int = 2,
    writes: int = 5000,
    rounds: int = 20,
    out: Callable[[str], None] = print,
) -> dict[str, Phase]:
    """Замеряет чтение и запись в схеме 0003 (без индексов) и в схеме 0004 (с индексами).

    Фазы чередуются: до → после → до → после. Нагрев процессора и фоновая нагрузка
    меняются от повтора к повтору, но достаются обеим фазам поровну.
    """
    quiet_alembic()
    revision = current_revision(admin_url)
    if revision not in (BASE_REVISION, INDEXED_REVISION):
        raise SystemExit(
            f"База {admin_url.database} на версии {revision or 'без миграций'}, а нужна"
            f" {BASE_REVISION}. Загрузите набор: python -m app.cli seed bench"
        )

    engine = create_engine(app_url, pool_pre_ping=True, pool_size=clients, max_overflow=clients)
    owner = create_engine(admin_url, poolclass=NullPool)
    probes = build_probes(pick_parameters(engine))
    phases: dict[str, Phase] = {}
    try:
        clean(owner)  # обе фазы начинаются с одного состояния базы
        for _ in range(repetitions):
            for name, target in PHASES:
                move(admin_url, target)
                sample = measure_reads(engine, probes, clients, window)
                if name in phases:
                    phases[name].extend(sample)
                else:
                    phases[name] = Phase(target, sample)
        for name, target in PHASES:  # запись — после всех замеров чтения
            move(admin_url, target)
            phases[name].writes = write_cost(owner, writes, rounds)
        clean(owner)
        setting = list(conditions(owner))
    finally:
        engine.dispose()
        owner.dispose()
    for line in setting:
        out(line)
    for line in report(phases, clients, window, repetitions, rounds):
        out(line)
    return phases


def conditions(owner: Engine) -> Iterator[str]:
    """На каком объёме мерили: таблицы bench-набора и размер новых индексов."""
    with owner.connect() as conn:
        names = conn.execute(text(
            "SELECT c.relname FROM pg_class c"
            " WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'm')"
            "   AND c.relname <> 'alembic_version'"
        )).scalars().all()
        tables = [
            (name, conn.execute(text(f'SELECT count(*) FROM "{name}"')).scalar_one(),
             conn.execute(text("SELECT pg_size_pretty(pg_total_relation_size(:name))"),
                          {"name": name}).scalar_one())
            for name in names
        ]
        wanted = ", ".join(f"'{name}'" for name in NEW_INDEXES)
        indexes = conn.execute(text(
            "SELECT c.relname, pg_size_pretty(pg_relation_size(c.oid))"
            f"  FROM pg_class c WHERE c.relname IN ({wanted}) ORDER BY 1"
        )).all()
    yield "### Условия: bench-набор"
    yield ""
    yield "| Таблица | Строк | Размер вместе с индексами |"
    yield "|---|---:|---:|"
    for name, rows, size in sorted(tables, key=lambda table: -table[1]):
        yield f"| {name} | {rows:_} | {size} |"
    yield ""
    yield "### Новые индексы миграции 0004"
    yield ""
    yield "| Индекс | Размер |"
    yield "|---|---:|"
    for name, size in indexes:
        yield f"| {name} | {size} |"
    yield ""


def report(
    phases: dict[str, Phase], clients: int, window: float, repetitions: int, rounds: int
) -> Iterator[str]:
    """Итог таблицами Markdown — их можно переносить в benchmarks/results.md."""
    before, after = phases["до"], phases["после"]
    pairs = list(zip(before.queries.values(), after.queries.values(), strict=True))
    load = f"секунд на запрос — {window:g} × {repetitions}"
    yield f"### Запросы под нагрузкой: клиентов — {clients}, {load}"
    yield ""
    yield (
        "| Запрос | До: p50, мс | До: p95, мс | До: зап/с |"
        " После: p50, мс | После: p95, мс | После: зап/с |"
    )
    yield "|---|---:|---:|---:|---:|---:|---:|"
    for first, second in pairs:
        yield (
            f"| {first.probe.title} | {first.p50:.2f} | {first.p95:.2f} | {first.per_second:.0f}"
            f" | {second.p50:.2f} | {second.p95:.2f} | {second.per_second:.0f} |"
        )

    yield ""
    yield "### Планы: время выполнения и страницы буферов — кэш / диск"
    yield ""
    yield "| Запрос | Операторов | До, мс | До, стр. | После, мс | После, стр. |"
    yield "|---|---:|---:|---:|---:|---:|"
    for first, second in pairs:
        yield (
            f"| {first.probe.title} | {len(first.plans)} | {first.ms:.2f}"
            f" | {first.buffers[0]}/{first.buffers[1]} | {second.ms:.2f}"
            f" | {second.buffers[0]}/{second.buffers[1]} |"
        )

    yield ""
    yield f"### Цена записи, мс на 1000 строк — медиана {rounds} раундов, в скобках децили 10–90 %"
    yield ""
    yield "| Операция | До | После | Разница |"
    yield "|---|---:|---:|---:|"
    for operation, title in WRITES.items():
        first, second = before.writes[operation], after.writes[operation]
        yield (
            f"| {title} | {first.median:.1f} ({first.low:.1f}–{first.high:.1f})"
            f" | {second.median:.1f} ({second.low:.1f}–{second.high:.1f})"
            f" | {100 * (second.median / first.median - 1):+.0f} % |"
        )


def print_plans(phases: dict[str, Phase]) -> None:
    """Полные планы: узлы доступа, число строк, буферы — по оператору на запрос."""
    for name, phase in phases.items():
        for measurement in phase.queries.values():
            print(f"\n===== {measurement.probe.title} — {name} ({phase.revision}) =====")
            for plan in measurement.plans:
                print(f"\n{plan.sql}\n\n{plan.text}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Замеры производительности на bench-базе.")
    parser.add_argument("--clients", type=int, default=4, help="параллельных клиентов")
    parser.add_argument(
        "--window", type=float, default=3.0, help="секунд на запрос в одном повторе"
    )
    parser.add_argument(
        "--repetitions", type=int, default=2, help="сколько раз пройти обе фазы — они чередуются"
    )
    parser.add_argument("--writes", type=int, default=5000, help="пробных строк в цене записи")
    parser.add_argument("--rounds", type=int, default=20, help="раундов в цене записи")
    parser.add_argument("--plans", action="store_true", help="печатать полные планы")
    args = parser.parse_args(argv)

    admin_url = MigratorSettings().db_url.set(database=BENCH_DATABASE)
    app_url = Settings().db_url.set(database=BENCH_DATABASE)
    try:
        phases = run(
            admin_url,
            app_url,
            args.clients,
            args.window,
            args.repetitions,
            args.writes,
            args.rounds,
        )
    except OperationalError as error:
        raise SystemExit(
            f"База {BENCH_DATABASE} недоступна: {error.orig.diag.message_primary}."
            " Загрузите набор: python -m app.cli seed bench"
        ) from error
    if args.plans:
        print_plans(phases)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
