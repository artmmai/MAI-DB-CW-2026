"""Синтаксис строк для пакетной загрузки: имена, типы и обязательность полей.

Это не повторение ограничений базы. Диапазоны, форматы, уникальность и ссылки
проверяет сама СУБД, а загрузчик ловит её отказы построчно. Здесь отсеивается то,
что база не объяснит понятно: пропущенные и лишние поля, неверные типы.
"""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.db import models


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AirportRow(Row):
    airport_id: int
    name: str
    city: str
    iata_code: str


class AircraftRow(Row):
    aircraft_id: int
    model: str
    registration_number: str
    capacity: int


class ServiceClassRow(Row):
    service_class_id: int
    name: str
    description: str


class TicketTemplateRow(Row):
    template_id: int
    service_class_id: int
    template_name: str
    baggage_kg: int
    refundable: bool
    changeable: bool


class DiscountRow(Row):
    discount_id: int
    name: str
    discount_type: str
    discount_value: Decimal
    start_date: datetime
    end_date: datetime


class FlightRow(Row):
    flight_id: int
    flight_number: str
    departure_airport_id: int
    arrival_airport_id: int
    aircraft_id: int
    departure_time: datetime
    arrival_time: datetime


class FlightFareRow(Row):
    flight_fare_id: int
    flight_id: int
    template_id: int
    price: Decimal
    available_seats: int


class FareDiscountRow(Row):
    flight_fare_id: int
    discount_id: int


class PassengerRow(Row):
    passenger_id: int
    first_name: str
    last_name: str
    passport_number: str


class BookingRow(Row):
    booking_id: int
    booking_code: str
    created_at: datetime
    status: str


class TicketRow(Row):
    ticket_id: int
    booking_id: int
    passenger_id: int
    flight_id: int
    flight_fare_id: int
    seat_number: str
    price: Decimal
    discount_id: int | None
    discount_amount: Decimal
    status: str


class PaymentRow(Row):
    payment_id: int
    booking_id: int
    amount: Decimal
    method: str | None
    status: str
    created_at: datetime
    paid_at: datetime | None
    refunded_at: datetime | None
    external_ref: str | None


class PriceHistoryRow(Row):
    price_history_id: int
    flight_fare_id: int
    price: Decimal
    changed_at: datetime


# Порядок важен: родители раньше детей, иначе внешние ключи отклонят строки.
TABLES: dict[str, tuple[type[Row], type[models.Base]]] = {
    "airports": (AirportRow, models.Airport),
    "aircraft": (AircraftRow, models.Aircraft),
    "service_classes": (ServiceClassRow, models.ServiceClass),
    "ticket_templates": (TicketTemplateRow, models.TicketTemplate),
    "discounts": (DiscountRow, models.Discount),
    "flights": (FlightRow, models.Flight),
    "flight_fares": (FlightFareRow, models.FlightFare),
    "fare_discounts": (FareDiscountRow, models.FareDiscount),
    "passengers": (PassengerRow, models.Passenger),
    "bookings": (BookingRow, models.Booking),
    "tickets": (TicketRow, models.Ticket),
    "payments": (PaymentRow, models.Payment),
    "price_history": (PriceHistoryRow, models.PriceHistory),
}
LOAD_ORDER = tuple(TABLES)
