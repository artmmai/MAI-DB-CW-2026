"""Построители эталонных строк и вызовы бизнес-функций в тестах."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import count

from sqlalchemy import insert, text
from sqlalchemy.engine import Connection, Engine

from app.db import models

BASE = datetime(2030, 6, 1, 8, 0, tzinfo=UTC)  # будущее: рейс ещё не отправился
_flight_numbers = count(1000)


# ===== Справочники и расписание =====


def airport(conn: Connection, iata: str, city: str = "Москва") -> int:
    return conn.execute(
        insert(models.Airport)
        .values(iata_code=iata, name=f"Аэропорт {iata}", city=city)
        .returning(models.Airport.airport_id)
    ).scalar_one()


def aircraft(
    conn: Connection,
    registration: str = "VP-BLL",
    capacity: int = 180,
    model: str = "Airbus A320",
) -> int:
    return conn.execute(
        insert(models.Aircraft)
        .values(registration_number=registration, capacity=capacity, model=model)
        .returning(models.Aircraft.aircraft_id)
    ).scalar_one()


def service_class(conn: Connection, name: str = "Эконом") -> int:
    return conn.execute(
        insert(models.ServiceClass)
        .values(name=name, description=f"Класс {name}")
        .returning(models.ServiceClass.service_class_id)
    ).scalar_one()


def template(
    conn: Connection,
    service_class_id: int,
    name: str = "Базовый",
    baggage_kg: int = 10,
    refundable: bool = False,
    changeable: bool = False,
) -> int:
    return conn.execute(
        insert(models.TicketTemplate)
        .values(
            service_class_id=service_class_id,
            template_name=name,
            baggage_kg=baggage_kg,
            refundable=refundable,
            changeable=changeable,
        )
        .returning(models.TicketTemplate.template_id)
    ).scalar_one()


def discount(
    conn: Connection,
    name: str,
    discount_type: str = "percent",
    value: Decimal = Decimal("10"),
    start: datetime | None = None,
    end: datetime | None = None,
) -> int:
    now = datetime.now(UTC)
    return conn.execute(
        insert(models.Discount)
        .values(
            name=name,
            discount_type=discount_type,
            discount_value=value,
            start_date=start or now - timedelta(days=1),
            end_date=end or now + timedelta(days=1),
        )
        .returning(models.Discount.discount_id)
    ).scalar_one()


def link_discount(conn: Connection, fare_id: int, discount_id: int) -> None:
    conn.execute(
        insert(models.FareDiscount).values(flight_fare_id=fare_id, discount_id=discount_id)
    )


def flight(
    conn: Connection,
    aircraft_id: int,
    departure_airport_id: int,
    arrival_airport_id: int,
    departure: datetime = BASE,
    hours: float = 2.5,
    number: str | None = None,
) -> int:
    return conn.execute(
        insert(models.Flight)
        .values(
            flight_number=number or f"SU{next(_flight_numbers)}",
            departure_airport_id=departure_airport_id,
            arrival_airport_id=arrival_airport_id,
            aircraft_id=aircraft_id,
            departure_time=departure,
            arrival_time=departure + timedelta(hours=hours),
        )
        .returning(models.Flight.flight_id)
    ).scalar_one()


def fare(
    conn: Connection,
    flight_id: int,
    template_id: int,
    price: Decimal = Decimal("5000"),
    seats: int = 10,
) -> int:
    return conn.execute(
        insert(models.FlightFare)
        .values(
            flight_id=flight_id,
            template_id=template_id,
            price=price,
            available_seats=seats,
        )
        .returning(models.FlightFare.flight_fare_id)
    ).scalar_one()


# ===== Продажа =====


def passenger(
    conn: Connection,
    first: str = "Иван",
    last: str = "Иванов",
    passport: str = "1234567890",
) -> int:
    return conn.execute(
        insert(models.Passenger)
        .values(first_name=first, last_name=last, passport_number=passport)
        .returning(models.Passenger.passenger_id)
    ).scalar_one()


def booking(conn: Connection, code: str = "ABC123", status: str = "pending") -> int:
    return conn.execute(
        insert(models.Booking)
        .values(booking_code=code, status=status)
        .returning(models.Booking.booking_id)
    ).scalar_one()


def ticket(
    conn: Connection,
    booking_id: int,
    passenger_id: int,
    flight_id: int,
    fare_id: int,
    seat: str,
    price: Decimal = Decimal("5000"),
    discount_id: int | None = None,
    discount_amount: Decimal = Decimal("0"),
    status: str = "issued",
) -> int:
    return conn.execute(
        insert(models.Ticket)
        .values(
            booking_id=booking_id,
            passenger_id=passenger_id,
            flight_id=flight_id,
            flight_fare_id=fare_id,
            seat_number=seat,
            price=price,
            discount_id=discount_id,
            discount_amount=discount_amount,
            status=status,
        )
        .returning(models.Ticket.ticket_id)
    ).scalar_one()


def passenger_item(
    seat: str,
    first: str = "Иван",
    last: str = "Иванов",
    passport: str = "1234567890",
) -> dict:
    return {"seat": seat, "first_name": first, "last_name": last, "passport_number": passport}


def passengers_for(*seats: str) -> list[dict]:
    """Пассажиры на указанные места: у каждого свой паспорт."""
    return [
        passenger_item(seat, passport=f"{number:010d}") for number, seat in enumerate(seats, 1)
    ]


def booking_payload(fare_id: int, seats, discount_id: int | None = None) -> dict:
    """Тело запроса POST /api/bookings."""
    return {
        "flight_fare_id": fare_id,
        "discount_id": discount_id,
        "passengers": passengers_for(*seats),
    }


def flight_payload(
    aircraft_id: int,
    departure_airport_id: int,
    arrival_airport_id: int,
    departure: datetime,
    hours: float = 2.5,
    number: str = "SU1500",
) -> dict:
    """Тело запроса POST /api/flights."""
    return {
        "flight_number": number,
        "departure_airport_id": departure_airport_id,
        "arrival_airport_id": arrival_airport_id,
        "aircraft_id": aircraft_id,
        "departure_time": departure.isoformat(),
        "arrival_time": (departure + timedelta(hours=hours)).isoformat(),
    }


# ===== Бизнес-функции и чтение результата =====


def book(conn: Connection, fare_id: int, items: list[dict], discount_id: int | None = None) -> str:
    return conn.execute(
        text("SELECT book_flight(:fare_id, CAST(:items AS jsonb), :discount_id)"),
        {
            "fare_id": fare_id,
            "items": json.dumps(items, ensure_ascii=False),
            "discount_id": discount_id,
        },
    ).scalar_one()


def pay(conn: Connection, code: str, method: str = "card", external_ref: str | None = None) -> None:
    conn.execute(
        text("SELECT pay_booking(:code, :method, :ref)"),
        {"code": code, "method": method, "ref": external_ref},
    )


def cancel(conn: Connection, code: str) -> None:
    conn.execute(text("SELECT cancel_booking(:code)"), {"code": code})


def booking_summary(conn: Connection, code: str) -> dict:
    return dict(
        conn.execute(
            text("SELECT * FROM v_booking_summary WHERE booking_code = :code"), {"code": code}
        ).mappings().one()
    )


def payment_row(conn: Connection, code: str) -> dict:
    return dict(
        conn.execute(
            text(
                "SELECT p.amount, p.method, p.status, p.paid_at, p.refunded_at, p.external_ref "
                "FROM payments p JOIN bookings b USING (booking_id) "
                "WHERE b.booking_code = :code"
            ),
            {"code": code},
        ).mappings().one()
    )


def seats_left(conn: Connection, fare_id: int) -> int:
    return conn.execute(
        text("SELECT available_seats FROM flight_fares WHERE flight_fare_id = :id"),
        {"id": fare_id},
    ).scalar_one()


def ticket_statuses(conn: Connection, code: str) -> list[str]:
    return list(
        conn.execute(
            text(
                "SELECT t.status FROM tickets t JOIN bookings b USING (booking_id) "
                "WHERE b.booking_code = :code ORDER BY t.seat_number"
            ),
            {"code": code},
        ).scalars()
    )


def audit_rows(conn: Connection, table: str, row_pk: int) -> list[tuple]:
    return conn.execute(
        text(
            "SELECT operation, changed_data FROM audit_log "
            "WHERE table_name = :table AND row_pk = :pk ORDER BY audit_id"
        ),
        {"table": table, "pk": row_pk},
    ).all()


def booking_id(conn: Connection, code: str) -> int:
    return conn.execute(
        text("SELECT booking_id FROM bookings WHERE booking_code = :code"), {"code": code}
    ).scalar_one()


def row_count(conn: Connection, table: str) -> int:
    return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


# ===== Типовой набор данных =====


@dataclass(frozen=True)
class World:
    """Один рейс с двумя тарифами; скидка привязана только к первому тарифу."""

    departure_airport: int
    arrival_airport: int
    aircraft: int
    flight: int
    template: int  # невозвратный шаблон тарифа
    refundable_template: int  # возвратный шаблон тарифа
    fare: int  # невозвратный: 5000, 10 мест
    refundable_fare: int  # возвратный: 12000, 5 мест
    discount: int  # 10 %, действует сейчас


def build_world(engine: Engine) -> World:
    with engine.begin() as conn:
        departure = airport(conn, "SVO")
        arrival = airport(conn, "LED")
        plane = aircraft(conn)
        flight_id = flight(conn, plane, departure, arrival)
        economy = service_class(conn)
        basic = template(conn, economy, name="Базовый")
        flex = template(conn, economy, name="Гибкий", refundable=True, changeable=True)
        basic_fare = fare(conn, flight_id, basic, price=Decimal("5000"), seats=10)
        flex_fare = fare(conn, flight_id, flex, price=Decimal("12000"), seats=5)
        sale = discount(conn, "Ранняя покупка")
        link_discount(conn, basic_fare, sale)
    return World(
        departure_airport=departure,
        arrival_airport=arrival,
        aircraft=plane,
        flight=flight_id,
        template=basic,
        refundable_template=flex,
        fare=basic_fare,
        refundable_fare=flex_fare,
        discount=sale,
    )
