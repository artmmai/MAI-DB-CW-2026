"""Минимальные права прикладной роли: что ей разрешено и что закрыто."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from builders import airport, discount
from dbkit import sqlstate

READABLE = (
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
    "v_flight_occupancy",
    "v_booking_summary",
    "v_flight_seat_map",
    "mv_route_revenue",
)

# Всё, что приложение не имеет права делать напрямую: структура базы, операционные
# данные (только через бизнес-функции), журнал аудита и история цены.
FORBIDDEN = (
    "CREATE TABLE hack (x integer)",
    "DELETE FROM tickets",
    "UPDATE tickets SET status = 'refunded'",
    "INSERT INTO tickets (booking_id, passenger_id, flight_id, flight_fare_id, "
    "seat_number, price, status) VALUES (1, 1, 1, 1, '01A', 1, 'issued')",
    "DELETE FROM bookings",
    "INSERT INTO bookings (booking_code, status) VALUES ('HACK01', 'paid')",
    "UPDATE bookings SET status = 'cancelled'",
    "DELETE FROM payments",
    "UPDATE payments SET status = 'refunded'",
    "INSERT INTO audit_log (table_name, operation, row_pk, changed_data) "
    "VALUES ('bookings', 'INSERT', 1, '{}')",
    "UPDATE audit_log SET operation = 'DELETE'",
    "DELETE FROM audit_log",
    "DELETE FROM price_history",
    "INSERT INTO price_history (flight_fare_id, price) VALUES (1, 1)",
    "UPDATE price_history SET price = 0",
)


def test_app_role_reads_tables_views_and_history(app_engine):
    with app_engine.connect() as conn:
        for name in READABLE:
            conn.execute(text(f'SELECT count(*) FROM "{name}"')).scalar_one()


@pytest.mark.parametrize("statement", FORBIDDEN)
def test_app_role_cannot_change_what_is_closed_to_it(app_engine, statement):
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        conn.execute(text(statement))
    assert sqlstate(error.value) == "42501"


def test_app_role_manages_reference_data_and_schedule(app_engine, world):
    with app_engine.begin() as conn:
        airport(conn, "VVO")
        discount(conn, "Сезонная")
        conn.execute(
            text("UPDATE flight_fares SET price = 5100 WHERE flight_fare_id = :id"),
            {"id": world.fare},
        )
        conn.execute(
            text("DELETE FROM flight_fares WHERE flight_fare_id = :id"),
            {"id": world.refundable_fare},
        )
    with app_engine.connect() as conn:
        # Смена цены приложением попала в историю: триггер пишет её от имени владельца.
        assert conn.execute(
            text("SELECT count(*) FROM price_history WHERE flight_fare_id = :id AND price = 5100"),
            {"id": world.fare},
        ).scalar_one() == 1


def test_app_role_refreshes_analytics(app_engine):
    with app_engine.begin() as conn:
        conn.execute(text("SELECT refresh_analytics()"))
