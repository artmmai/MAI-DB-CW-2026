"""Скрипт замеров: проходит обе фазы на контрольных данных и не трогает набор."""

import pytest
from sqlalchemy import text

from app.db.bootstrap import current_revision
from ledger import build_ledger
from scripts import benchmark
from scripts.benchmark import PHASES, run

HEADINGS = [
    "### Условия: bench-набор",
    "### Новые индексы миграции 0004",
    "### Запросы под нагрузкой: клиентов — 2, секунд на запрос — 0.2 × 2",
    "### Планы: время выполнения и страницы буферов — кэш / диск",
    "### Цена записи, мс на 1000 строк — медиана 2 раундов, в скобках децили 10–90 %",
]


def test_benchmark_measures_both_phases_and_keeps_the_data(
    migrator, app_settings, db_name, mig_engine, app_engine
):
    build_ledger(mig_engine, app_engine)
    admin_url = migrator.db_url.set(database=db_name)
    app_url = app_settings.model_copy(update={"db_name": db_name}).db_url
    lines: list[str] = []

    phases = run(
        admin_url, app_url, clients=2, window=0.2, writes=20, rounds=2, out=lines.append
    )

    assert [(name, phase.revision) for name, phase in phases.items()] == list(PHASES)
    assert current_revision(admin_url) == "0004"  # после замеров база остаётся с индексами
    for phase in phases.values():
        assert len(phase.queries) == 6
        for measurement in phase.queries.values():
            assert measurement.plans, measurement.probe.key
            assert all("Execution Time" in plan.text for plan in measurement.plans)
            assert measurement.latencies  # под нагрузкой запрос выполнен хотя бы раз
        assert all(0 < cost.low <= cost.median <= cost.high for cost in phase.writes.values())
    # Каждый оператор запроса снят с планом — не только первый.
    assert [len(phase.queries["bookings_page"].plans) for phase in phases.values()] == [3, 3]
    assert len(phases["до"].queries["booking_history"].plans) == 2

    assert [line for line in lines if line.startswith("### ")] == HEADINGS
    with mig_engine.connect() as conn:
        # Пробные вставки и обновления откатываются вместе с их записями в журнале.
        bookings = conn.execute(text("SELECT count(*) FROM bookings")).scalar_one()
        probe_audit = conn.execute(text(
            "SELECT count(*) FROM audit_log WHERE table_name = 'bookings'"
            "  AND row_pk > (SELECT max(booking_id) FROM bookings)"
        )).scalar_one()
    assert (bookings, probe_audit) == (10, 0)


def explain_text(root_buffers: str) -> str:
    return (
        "Aggregate  (cost=1.00..1.01 rows=1 width=8) (actual time=0.010..0.010 rows=1 loops=1)\n"
        f"  Buffers: {root_buffers}\n"
        "  ->  Seq Scan on bookings  (actual time=0.008..0.008 rows=10 loops=1)\n"
        "        Buffers: shared hit=30 read=2\n"
        "Planning:\n"
        "  Buffers: shared hit=900\n"
        "Planning Time: 1.500 ms\n"
        "Execution Time: 0.520 ms\n"
    )


def plan_with(root_buffers: str) -> benchmark.Plan:
    return benchmark.Plan(sql="SELECT count(*) FROM bookings", text=explain_text(root_buffers))


def test_plan_buffers_belong_to_the_root_node_and_to_execution():
    plan = plan_with("shared hit=40 read=2")

    # Корневой узел вместе с дочерними; каталог планировщика и temp-файлы не в счёт.
    assert plan.buffers == (40, 2)
    assert plan.ms == 0.52


@pytest.mark.parametrize(
    ("root_buffers", "expected"),
    [
        ("shared hit=757", (757, 0)),
        ("shared hit=10 read=3 dirtied=1", (10, 3)),
        ("shared hit=10 temp read=5 written=2", (10, 0)),
        ("temp read=7", (0, 0)),
    ],
)
def test_plan_buffers_split_cache_disk_and_temporary_files(root_buffers, expected):
    assert plan_with(root_buffers).buffers == expected


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1",
        # многострочный SQL в сервисах начинается с перевода строки
        "\n    SELECT a.changed_at\n      FROM audit_log",
        "-- Комментарий в начале файла\n-- и ещё один\nSELECT p.passport_number FROM passengers p",
        "\n\nWITH daily AS (SELECT 1) SELECT * FROM daily",
    ],
)
def test_capture_keeps_reads_that_start_with_comments_or_whitespace(statement):
    assert benchmark.is_read(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO bookings DEFAULT VALUES",
        "\n-- журнал\nUPDATE bookings SET status = 'paid'",
        "SET lock_timeout = 5",
    ],
)
def test_capture_ignores_writes_and_settings(statement):
    assert not benchmark.is_read(statement)
