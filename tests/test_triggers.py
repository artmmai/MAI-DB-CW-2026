"""Серверная логика: триггеры истории цены, аудита и защиты билета."""

from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from builders import audit_rows, book, booking, booking_id, passengers_for
from dbkit import sqlstate


def price_history(conn, fare_id: int) -> list[Decimal]:
    return list(
        conn.execute(
            text(
                "SELECT price FROM price_history WHERE flight_fare_id = :id "
                "ORDER BY price_history_id"
            ),
            {"id": fare_id},
        ).scalars()
    )


def test_price_history_gets_initial_price_and_only_real_changes(mig_engine, world):
    with mig_engine.connect() as conn:
        assert price_history(conn, world.fare) == [Decimal("5000.00")]

    with mig_engine.begin() as conn:
        conn.execute(
            text("UPDATE flight_fares SET available_seats = available_seats - 1 "
                 "WHERE flight_fare_id = :id"),
            {"id": world.fare},
        )
        conn.execute(
            text("UPDATE flight_fares SET price = price WHERE flight_fare_id = :id"),
            {"id": world.fare},
        )
    with mig_engine.connect() as conn:
        assert price_history(conn, world.fare) == [Decimal("5000.00")]

    with mig_engine.begin() as conn:
        conn.execute(text("UPDATE flight_fares SET price = 6000 WHERE flight_fare_id = :id"),
                     {"id": world.fare})
        conn.execute(text("UPDATE flight_fares SET price = 5500 WHERE flight_fare_id = :id"),
                     {"id": world.fare})
    with mig_engine.connect() as conn:
        assert price_history(conn, world.fare) == [
            Decimal("5000.00"),
            Decimal("6000.00"),
            Decimal("5500.00"),
        ]


def test_audit_logs_operations_with_changed_columns(mig_engine, world):
    with mig_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
        key = booking_id(conn, code)

        rows = audit_rows(conn, "bookings", key)
        assert [operation for operation, _ in rows] == ["INSERT"]
        assert rows[0][1]["status"] == {"old": None, "new": "pending"}
        assert rows[0][1]["booking_code"]["new"] == code

        conn.execute(text("UPDATE bookings SET status = 'paid' WHERE booking_id = :id"),
                     {"id": key})
        conn.execute(text("UPDATE bookings SET status = status WHERE booking_id = :id"),
                     {"id": key})  # ничего не изменилось — записи в журнале не будет
        rows = audit_rows(conn, "bookings", key)
        assert [operation for operation, _ in rows] == ["INSERT", "UPDATE"]
        assert rows[1][1] == {"status": {"old": "pending", "new": "paid"}}


def test_audit_logs_deletes(mig_engine):
    with mig_engine.begin() as conn:
        key = booking(conn, code="ZZZ999")
        conn.execute(text("DELETE FROM bookings WHERE booking_id = :id"), {"id": key})
        rows = audit_rows(conn, "bookings", key)
    assert [operation for operation, _ in rows] == ["INSERT", "DELETE"]
    assert rows[1][1]["booking_code"] == {"old": "ZZZ999", "new": None}


def test_ticket_composition_and_lifecycle_are_guarded(mig_engine, world):
    with mig_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
    with mig_engine.connect() as conn:
        ticket_id = conn.execute(
            text(
                "SELECT t.ticket_id FROM tickets t JOIN bookings b USING (booking_id) "
                "WHERE b.booking_code = :code"
            ),
            {"code": code},
        ).scalar_one()

    forbidden = (
        "UPDATE tickets SET price = 1 WHERE ticket_id = :ticket",
        "UPDATE tickets SET seat_number = '13A' WHERE ticket_id = :ticket",
        "UPDATE tickets SET status = 'refunded' WHERE ticket_id = :ticket",
    )
    for statement in forbidden:
        with pytest.raises(DBAPIError) as error, mig_engine.begin() as conn:
            conn.execute(text(statement), {"ticket": ticket_id})
        assert sqlstate(error.value) == "23000"

    with mig_engine.begin() as conn:  # reserved → issued → refunded — допустимо
        conn.execute(text("UPDATE tickets SET status = 'issued' WHERE ticket_id = :ticket"),
                     {"ticket": ticket_id})
        conn.execute(text("UPDATE tickets SET status = 'refunded' WHERE ticket_id = :ticket"),
                     {"ticket": ticket_id})
    with pytest.raises(DBAPIError), mig_engine.begin() as conn:  # обратно — нет
        conn.execute(text("UPDATE tickets SET status = 'issued' WHERE ticket_id = :ticket"),
                     {"ticket": ticket_id})
