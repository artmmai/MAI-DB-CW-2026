"""Миграции: применяются с нуля, переносят данные версии 1, отклоняют противоречия."""

from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from dbkit import HEAD, PROJECT_ROOT, downgrade, upgrade

V1_SAMPLE = PROJECT_ROOT / "sql" / "demo" / "v1_sample_data.sql"

ALL_TABLES = {
    "airports",
    "aircraft",
    "service_classes",
    "ticket_templates",
    "discounts",
    "flights",
    "flight_fares",
    "fare_discounts",
    "price_history",
    "passengers",
    "bookings",
    "tickets",
    "payments",
    "audit_log",
}

ALL_FUNCTIONS = {
    "audit_row",
    "flight_fares_log_price",
    "tickets_guard",
    "book_flight",
    "pay_booking",
    "cancel_booking",
    "refresh_analytics",
}

TICKETS = (
    "SELECT ticket_id, booking_id, passenger_id, seat_number, price, discount_amount "
    "FROM tickets ORDER BY ticket_id"
)


def load_v1_sample(engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(V1_SAMPLE.read_text(encoding="utf-8"))


def tables(conn) -> set[str]:
    rows = conn.execute(text(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
    ))
    return set(rows.scalars())


def test_all_migrations_apply_to_empty_database(empty_engine):
    upgrade(empty_engine, "head")

    with empty_engine.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        names = tables(conn)
        functions = set(conn.execute(text(
            # Функции расширения btree_gist попадают в схему public вместе с нашими:
            # отсеиваем их по признаку принадлежности расширению.
            "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND NOT EXISTS ("
            "    SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')"
        )).scalars())

    assert version == HEAD
    assert names == ALL_TABLES | {"alembic_version"}
    assert functions == ALL_FUNCTIONS


def test_migration_moves_v1_data_to_new_model(empty_engine):
    upgrade(empty_engine, "0001")
    load_v1_sample(empty_engine)

    with empty_engine.connect() as conn:
        tickets_before = conn.execute(text(TICKETS)).all()
        history_before = conn.execute(text("SELECT count(*) FROM price_history")).scalar_one()
        audit_before = conn.execute(text("SELECT count(*) FROM audit_log")).scalar_one()

    upgrade(empty_engine, "head")

    with empty_engine.connect() as conn:
        assert conn.execute(text(TICKETS)).all() == tickets_before
        assert dict(conn.execute(text("SELECT ticket_id, status FROM tickets")).all()) == {
            1: "issued",
            2: "issued",
            3: "cancelled",
            4: "issued",
        }
        assert dict(conn.execute(text("SELECT booking_id, status FROM bookings")).all()) == {
            1: "paid",
            2: "cancelled",
            3: "paid",
        }
        payments = conn.execute(text(
            "SELECT booking_id, amount, status, method FROM payments ORDER BY booking_id"
        )).all()
        assert payments == [
            (1, Decimal("9250.00"), "succeeded", None),
            (3, Decimal("25000.00"), "succeeded", None),
        ]
        assert conn.execute(text("SELECT count(*) FROM price_history")).scalar_one() == (
            history_before
        )
        assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar_one() >= audit_before
        assert conn.execute(text(
            "SELECT available_seats FROM flight_fares WHERE flight_fare_id = 1"
        )).scalar_one() == 18


def test_migration_refuses_inconsistent_v1_data_and_stays_on_v1(empty_engine):
    upgrade(empty_engine, "0001")
    load_v1_sample(empty_engine)
    with empty_engine.begin() as conn:
        # Скидка 2 к тарифу 4 не привязана: в версии 1 ничто не мешало продать такой билет.
        conn.execute(text(
            "INSERT INTO tickets (ticket_id, booking_id, passenger_id, flight_id, "
            "flight_fare_id, seat_number, price, discount_id, discount_amount) "
            "OVERRIDING SYSTEM VALUE VALUES (99, 2, 3, 3, 4, '6C', 5500, 2, 2000)"
        ))

    with pytest.raises(DBAPIError) as error:
        upgrade(empty_engine, "head")

    assert "не привязанной к их тарифу" in str(error.value)
    with empty_engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001"
        assert "payments" not in tables(conn)


def test_migration_refuses_unknown_booking_status(empty_engine):
    upgrade(empty_engine, "0001")
    load_v1_sample(empty_engine)
    with empty_engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO bookings (booking_id, booking_code, created_at, status) "
            "OVERRIDING SYSTEM VALUE VALUES (99, 'XXX999', now(), 'done')"
        ))

    with pytest.raises(DBAPIError) as error:
        upgrade(empty_engine, "head")

    assert "вне словаря версии 1" in str(error.value)


def test_downgrade_removes_everything_and_schema_builds_again(empty_engine):
    upgrade(empty_engine, "head")
    downgrade(empty_engine, "base")
    with empty_engine.connect() as conn:
        # Служебную таблицу версий Alembic не удаляет — только очищает.
        assert tables(conn) == {"alembic_version"}
        assert conn.execute(text("SELECT count(*) FROM alembic_version")).scalar_one() == 0

    upgrade(empty_engine, "head")
    with empty_engine.connect() as conn:
        assert tables(conn) == ALL_TABLES | {"alembic_version"}


PERF_INDEXES = {"ix_audit_log_record", "ix_bookings_created_at"}


def valid_indexes(conn) -> set[str]:
    names = ", ".join(f"'{name}'" for name in sorted(PERF_INDEXES))
    return set(conn.execute(text(
        # indisvalid: прерванный CREATE INDEX CONCURRENTLY оставляет индекс, который
        # построен не до конца и в запросах не участвует.
        "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
        f"WHERE c.relname IN ({names}) AND i.indisvalid"
    )).scalars())


def test_perf_indexes_are_built_by_0004_and_removed_by_downgrade(empty_engine):
    upgrade(empty_engine, "0003")
    with empty_engine.connect() as conn:
        assert valid_indexes(conn) == set()

    upgrade(empty_engine, "head")
    with empty_engine.connect() as conn:
        assert valid_indexes(conn) == PERF_INDEXES
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0004"

    downgrade(empty_engine, "0003")
    with empty_engine.connect() as conn:
        assert valid_indexes(conn) == set()
