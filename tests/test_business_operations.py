"""Бизнес-операции так, как их вызывает приложение."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from builders import (
    BASE,
    book,
    booking_summary,
    cancel,
    discount,
    fare,
    flight,
    link_discount,
    passenger_item,
    passengers_for,
    pay,
    payment_row,
    seats_left,
    ticket_statuses,
)
from dbkit import constraint_name, sqlstate


def test_booking_reserves_seats_and_waits_for_payment(app_engine, world):
    with app_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A", "12B"), discount_id=world.discount)

    with app_engine.connect() as conn:
        summary = booking_summary(conn, code)
        payment = payment_row(conn, code)
        left = seats_left(conn, world.fare)
        statuses = ticket_statuses(conn, code)

    assert summary["status"] == "pending"
    assert summary["payment_status"] == "pending"
    assert summary["ticket_count"] == 2
    assert summary["total_amount"] == Decimal("9000.00")  # (5000 − 10 %) × 2
    assert payment["amount"] == Decimal("9000.00")
    assert payment["status"] == "pending"
    assert payment["method"] is None
    assert left == 8
    assert statuses == ["reserved", "reserved"]


def test_payment_issues_tickets(app_engine, world):
    with app_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
    with app_engine.begin() as conn:
        pay(conn, code, method="sbp", external_ref="op-123")

    with app_engine.connect() as conn:
        summary = booking_summary(conn, code)
        payment = payment_row(conn, code)
        statuses = ticket_statuses(conn, code)

    assert summary["status"] == "paid"
    assert summary["payment_status"] == "succeeded"
    assert payment["method"] == "sbp"
    assert payment["external_ref"] == "op-123"
    assert payment["paid_at"] is not None
    assert payment["refunded_at"] is None
    assert statuses == ["issued"]


def test_paid_booking_is_refunded_on_cancel(app_engine, world):
    with app_engine.begin() as conn:
        code = book(conn, world.refundable_fare, passengers_for("1A"))
        pay(conn, code)
    with app_engine.begin() as conn:
        cancel(conn, code)

    with app_engine.connect() as conn:
        summary = booking_summary(conn, code)
        payment = payment_row(conn, code)
        statuses = ticket_statuses(conn, code)
        left = seats_left(conn, world.refundable_fare)

    assert summary["status"] == "cancelled"
    assert summary["payment_status"] == "refunded"
    assert payment["refunded_at"] is not None
    assert statuses == ["refunded"]
    assert left == 5  # место вернулось в тариф


def test_unpaid_booking_is_cancelled_without_money(app_engine, world):
    with app_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
        cancel(conn, code)

    with app_engine.connect() as conn:
        summary = booking_summary(conn, code)
        statuses = ticket_statuses(conn, code)
        left = seats_left(conn, world.fare)

    assert summary["status"] == "cancelled"
    assert summary["payment_status"] == "cancelled"
    assert statuses == ["cancelled"]
    assert left == 10


def test_seat_freed_by_cancel_can_be_sold_again(app_engine, world):
    with app_engine.begin() as conn:
        first = book(conn, world.refundable_fare, passengers_for("1A"))
        cancel(conn, first)
        second = book(conn, world.refundable_fare, passengers_for("1A"))

    with app_engine.connect() as conn:
        assert ticket_statuses(conn, second) == ["reserved"]
        assert seats_left(conn, world.refundable_fare) == 4


def test_existing_passenger_is_reused_by_passport(app_engine, world):
    person = passenger_item("12A", passport="1234567890")
    with app_engine.begin() as conn:
        book(conn, world.fare, [person])
        book(conn, world.fare, [passenger_item("12B", passport="1234567890")])

    with app_engine.connect() as conn:
        assert conn.execute(
            text("SELECT count(*) FROM passengers WHERE passport_number = '1234567890'")
        ).scalar_one() == 1


# ===== Отказы =====


def test_last_seat_is_sold_only_once(app_engine, mig_engine, world):
    with mig_engine.begin() as conn:
        small_flight = flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            departure=BASE + timedelta(days=1),
        )
        single = fare(conn, small_flight, world.template, seats=1)
    with app_engine.begin() as conn:
        book(conn, single, passengers_for("12A"))

    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        book(conn, single, passengers_for("12B"))

    assert sqlstate(error.value) == "U0001"
    with app_engine.connect() as conn:
        assert seats_left(conn, single) == 0


def test_more_passengers_than_seats_left(app_engine, world):
    seats = [f"{row}A" for row in range(1, 12)]  # 11 мест при 10 свободных
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        book(conn, world.fare, passengers_for(*seats))
    assert sqlstate(error.value) == "U0001"
    with app_engine.connect() as conn:
        assert seats_left(conn, world.fare) == 10


def test_unknown_fare_is_reported_as_not_found(app_engine):
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        book(conn, 999999, passengers_for("12A"))
    assert sqlstate(error.value) == "P0002"


def test_taken_seat_is_refused_and_seat_count_stays_correct(app_engine, world):
    with app_engine.begin() as conn:
        book(conn, world.fare, passengers_for("12A"))

    with pytest.raises(IntegrityError) as error, app_engine.begin() as conn:
        book(conn, world.refundable_fare, passengers_for("12A"))  # другой тариф, тот же рейс

    assert constraint_name(error.value) == "tickets_active_seat_uq"
    with app_engine.connect() as conn:
        # Списание мест откатилось вместе с транзакцией.
        assert seats_left(conn, world.refundable_fare) == 5


@pytest.mark.parametrize("seat", ["12", "31A"])  # не по формату; нет в компоновке (30 рядов)
def test_seat_outside_cabin_is_refused(app_engine, world, seat):
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        book(conn, world.fare, [passenger_item(seat)])
    assert sqlstate(error.value) == "U0008"
    with app_engine.connect() as conn:
        assert seats_left(conn, world.fare) == 10


def test_discount_must_be_linked_and_active(app_engine, mig_engine, world):
    with mig_engine.begin() as conn:
        unlinked = discount(conn, "Не привязана")
        expired = discount(
            conn,
            "Истёкшая",
            start=datetime.now(UTC) - timedelta(days=2),
            end=datetime.now(UTC) - timedelta(days=1),
        )
        link_discount(conn, world.fare, expired)

    for wrong_discount in (unlinked, expired, world.discount + 1000):
        with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
            book(conn, world.fare, passengers_for("12A"), discount_id=wrong_discount)
        assert sqlstate(error.value) == "U0002"
    with app_engine.connect() as conn:
        assert seats_left(conn, world.fare) == 10


@pytest.mark.parametrize(
    "items",
    [
        [],
        [passenger_item("12A"), passenger_item("12A", passport="9999999999")],
        [passenger_item("12A"), passenger_item("12B")],  # один паспорт на два места
        [{"seat": "12A", "first_name": "Иван", "last_name": "Иванов"}],
    ],
    ids=["empty", "same-seat", "same-passenger", "no-passport"],
)
def test_malformed_booking_request_is_refused(app_engine, world, items):
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        book(conn, world.fare, items)
    assert sqlstate(error.value) == "U0006"


def test_booking_cannot_be_paid_twice(app_engine, world):
    with app_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
        pay(conn, code)
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        pay(conn, code)
    assert sqlstate(error.value) == "U0003"


def test_cancelled_booking_cannot_be_cancelled_twice(app_engine, world):
    with app_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
        cancel(conn, code)
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        cancel(conn, code)
    assert sqlstate(error.value) == "U0004"
    with app_engine.connect() as conn:
        assert seats_left(conn, world.fare) == 10  # место не вернулось второй раз


def test_non_refundable_fare_keeps_money(app_engine, world):
    with app_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
        pay(conn, code)
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        cancel(conn, code)
    assert sqlstate(error.value) == "U0005"
    with app_engine.connect() as conn:
        assert booking_summary(conn, code)["status"] == "paid"
        assert ticket_statuses(conn, code) == ["issued"]


def test_booking_of_departed_flight_cannot_be_cancelled(app_engine, mig_engine, world):
    with mig_engine.begin() as conn:
        departed = flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            departure=datetime.now(UTC) - timedelta(days=1),
        )
        departed_fare = fare(conn, departed, world.refundable_template)
    with app_engine.begin() as conn:
        code = book(conn, departed_fare, passengers_for("1A"))
        pay(conn, code)
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        cancel(conn, code)
    assert sqlstate(error.value) == "U0010"


@pytest.mark.parametrize("operation", [pay, cancel])
def test_unknown_booking_code_is_not_found(app_engine, operation):
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        operation(conn, "NOCODE")
    assert sqlstate(error.value) == "P0002"


# ===== Аналитика =====


def test_route_revenue_counts_paid_tickets_only(app_engine, world):
    with app_engine.begin() as conn:
        paid = book(conn, world.fare, passengers_for("12A", "12B"))
        pay(conn, paid)
        book(conn, world.refundable_fare, passengers_for("1A"))  # не оплачено
        conn.execute(text("SELECT refresh_analytics()"))

    with app_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT departure_iata, arrival_iata, tickets_sold, revenue "
            "FROM mv_route_revenue"
        )).all()

    assert rows == [("SVO", "LED", 2, Decimal("10000.00"))]
