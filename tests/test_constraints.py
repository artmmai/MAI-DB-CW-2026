"""Целостность: ограничения схемы отвергают некорректные данные."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import count

import pytest
from sqlalchemy import insert, text
from sqlalchemy.exc import IntegrityError

from app.db import models
from builders import (
    BASE,
    aircraft,
    airport,
    booking,
    discount,
    fare,
    flight,
    passenger,
    template,
    ticket,
)
from dbkit import constraint_name

_people = count(500)


def sell(conn, world, seat: str, fare_id: int | None = None, **overrides) -> int:
    """Билет на рейс из world: отдельная бронь и отдельный пассажир."""
    booking_id = booking(conn, code=f"B{next(_people):05d}")
    passenger_id = passenger(conn, passport=f"{next(_people):010d}")
    return ticket(
        conn,
        booking_id,
        passenger_id,
        world.flight,
        fare_id or world.fare,
        seat,
        **overrides,
    )


# ===== Справочники =====


def test_airport_code_is_three_uppercase_letters(mig_engine):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        airport(conn, "moscow")
    assert constraint_name(error.value) == "airports_iata_code_format_ck"


def test_airport_code_is_unique(mig_engine):
    with mig_engine.begin() as conn:
        airport(conn, "SVO")
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        airport(conn, "SVO")
    assert constraint_name(error.value) == "airports_iata_code_uq"


def test_aircraft_capacity_is_positive(mig_engine):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        aircraft(conn, capacity=0)
    assert constraint_name(error.value) == "aircraft_capacity_ck"


def test_percent_discount_cannot_exceed_100(mig_engine):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        discount(conn, "Слишком щедрая", value=Decimal("150"))
    assert constraint_name(error.value) == "discounts_discount_value_ck"


def test_fixed_discount_must_be_positive(mig_engine):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        discount(conn, "Бесплатно", discount_type="fixed", value=0)
    assert constraint_name(error.value) == "discounts_discount_value_ck"


def test_discount_period_is_not_empty(mig_engine):
    now = datetime.now(UTC)
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        discount(conn, "Невозможная", start=now, end=now - timedelta(days=1))
    assert constraint_name(error.value) == "discounts_dates_ck"


def test_template_name_is_unique_within_service_class(mig_engine):
    with mig_engine.begin() as conn:
        economy_id = conn.execute(
            insert(models.ServiceClass).values(name="Эконом", description="").returning(
                models.ServiceClass.service_class_id
            )
        ).scalar_one()
        template(conn, economy_id, name="Базовый")
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        template(conn, economy_id, name="Базовый")
    assert constraint_name(error.value) == "ticket_templates_service_class_id_template_name_uq"


# ===== Расписание и тарифы =====


def test_flight_arrives_after_departure(mig_engine, world):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            hours=-1,
        )
    assert constraint_name(error.value) == "flights_time_order_ck"


def test_flight_does_not_fly_to_itself(mig_engine, world):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.departure_airport,
            departure=BASE + timedelta(days=1),
        )
    assert constraint_name(error.value) == "flights_distinct_airports_ck"


def test_same_flight_number_cannot_depart_twice_at_once(mig_engine, world):
    tomorrow = BASE + timedelta(days=1)
    with mig_engine.begin() as conn:
        second_plane = aircraft(conn, registration="VQ-BJV")
        third_airport = airport(conn, "VVO")
        flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            departure=tomorrow,
            number="SU777",
        )
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        flight(
            conn,
            second_plane,
            world.departure_airport,
            third_airport,
            departure=tomorrow,
            number="SU777",
        )
    assert constraint_name(error.value) == "flights_flight_number_departure_time_uq"


def test_aircraft_cannot_fly_two_overlapping_flights(mig_engine, world):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            departure=BASE + timedelta(hours=1),
        )
    assert constraint_name(error.value) == "flights_aircraft_no_overlap_ex"


def test_aircraft_can_fly_back_to_back(mig_engine, world):
    with mig_engine.begin() as conn:
        flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            departure=BASE + timedelta(hours=2.5),
        )


def test_fare_cannot_have_negative_price_or_seat_count(mig_engine, world):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        fare(conn, world.flight, world.template, price=Decimal("-1"))
    assert constraint_name(error.value) == "flight_fares_price_ck"
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        fare(conn, world.flight, world.template, seats=-1)
    assert constraint_name(error.value) == "flight_fares_available_seats_ck"


def test_one_fare_per_template_per_flight(mig_engine, world):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        fare(conn, world.flight, world.template)
    assert constraint_name(error.value) == "flight_fares_flight_id_template_id_uq"


def test_deleting_flight_removes_its_fares_history_and_links(mig_engine, world):
    with mig_engine.begin() as conn:
        conn.execute(text("DELETE FROM flights WHERE flight_id = :id"), {"id": world.flight})
    with mig_engine.connect() as conn:
        for table in ("flight_fares", "price_history", "fare_discounts"):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0


def test_flight_with_sold_tickets_cannot_be_deleted(mig_engine, world):
    with mig_engine.begin() as conn:
        sell(conn, world, "12A")
    with pytest.raises(IntegrityError), mig_engine.begin() as conn:
        conn.execute(text("DELETE FROM flights WHERE flight_id = :id"), {"id": world.flight})
    with mig_engine.connect() as conn:
        assert conn.execute(
            text("SELECT count(*) FROM flights WHERE flight_id = :id"), {"id": world.flight}
        ).scalar_one() == 1


# ===== Продажа =====


def test_passenger_is_identified_by_passport(mig_engine):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        passenger(conn, passport="PASSPORT")
    assert constraint_name(error.value) == "passengers_passport_number_format_ck"
    with mig_engine.begin() as conn:
        passenger(conn, passport="1234567890")
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        passenger(conn, first="Пётр", passport="1234567890")
    assert constraint_name(error.value) == "passengers_passport_number_uq"


def test_booking_code_is_six_characters_and_unique(mig_engine):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        booking(conn, code="abc")
    assert constraint_name(error.value) == "bookings_booking_code_format_ck"
    with mig_engine.begin() as conn:
        booking(conn, code="ABC123")
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        booking(conn, code="ABC123")
    assert constraint_name(error.value) == "bookings_booking_code_uq"


def test_booking_status_comes_from_dictionary(mig_engine):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        booking(conn, status="done")
    assert constraint_name(error.value) == "bookings_status_ck"


def test_only_one_active_ticket_per_seat(mig_engine, world):
    with mig_engine.begin() as conn:
        sell(conn, world, "12A")
        sell(conn, world, "12A", status="refunded")  # место освобождено — снова свободно
        sell(conn, world, "12A", status="cancelled")
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        sell(conn, world, "12A", fare_id=world.refundable_fare)
    assert constraint_name(error.value) == "tickets_active_seat_uq"


def test_ticket_fare_must_belong_to_ticket_flight(mig_engine, world):
    with mig_engine.begin() as conn:
        tomorrow = flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            departure=BASE + timedelta(days=1),
        )
        tomorrow_fare = fare(conn, tomorrow, world.template)
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        sell(conn, world, "12A", fare_id=tomorrow_fare)
    assert constraint_name(error.value) == "tickets_flight_fare_id_flight_id_fk"


def test_ticket_discount_must_be_linked_to_fare(mig_engine, world):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        sell(
            conn,
            world,
            "12A",
            fare_id=world.refundable_fare,
            discount_id=world.discount,
            discount_amount=Decimal("1200"),
        )
    assert constraint_name(error.value) == "tickets_flight_fare_id_discount_id_fk"
    with mig_engine.begin() as conn:
        sell(conn, world, "12A", discount_id=world.discount, discount_amount=Decimal("500"))
        sell(conn, world, "12B", discount_id=None)  # без скидки — нормально


def test_ticket_seat_and_amounts_are_sane(mig_engine, world):
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        sell(conn, world, "12")
    assert constraint_name(error.value) == "tickets_seat_number_format_ck"
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        sell(conn, world, "12A", price=Decimal("100"), discount_amount=Decimal("101"))
    assert constraint_name(error.value) == "tickets_discount_amount_ck"
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        sell(conn, world, "12A", status="flown")
    assert constraint_name(error.value) == "tickets_status_ck"


def test_payment_timestamps_and_method_match_status(mig_engine):
    with mig_engine.begin() as conn:
        booking_id = booking(conn)
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        conn.execute(
            insert(models.Payment).values(booking_id=booking_id, amount=1, status="succeeded")
        )
    assert constraint_name(error.value) == "payments_timestamps_ck"
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        conn.execute(
            insert(models.Payment).values(
                booking_id=booking_id, amount=1, status="pending", method="cash"
            )
        )
    assert constraint_name(error.value) == "payments_method_ck"
    with pytest.raises(IntegrityError) as error, mig_engine.begin() as conn:
        conn.execute(
            insert(models.Payment).values(booking_id=booking_id, amount=1, status="pending")
        )
        conn.execute(
            insert(models.Payment).values(booking_id=booking_id, amount=1, status="pending")
        )
    assert constraint_name(error.value) == "payments_booking_id_uq"
