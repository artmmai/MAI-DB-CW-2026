"""Модели SQLAlchemy: итоговое состояние схемы после всех миграций.

Миграции написаны на SQL вручную, а модели повторяют ту же схему для приложения.
Тест test_schema_matches_models сверяет их с базой командой `alembic check`.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, ExcludeConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.schema import MetaData
from sqlalchemy.sql import func

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "%(table_name)s_%(column_0_N_name)s_uq",
    "ck": "%(table_name)s_%(constraint_name)s_ck",
    "fk": "%(table_name)s_%(column_0_N_name)s_fk",
    "pk": "%(table_name)s_pk",
    "ex": "%(table_name)s_%(constraint_name)s_ex",
}

RESTRICT = {"ondelete": "RESTRICT", "onupdate": "NO ACTION"}
CASCADE = {"ondelete": "CASCADE", "onupdate": "NO ACTION"}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Airport(Base):
    __tablename__ = "airports"

    airport_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    city: Mapped[str] = mapped_column(Text, nullable=False)
    iata_code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)

    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="name_len"),
        CheckConstraint("char_length(city) BETWEEN 1 AND 80", name="city_len"),
        CheckConstraint("iata_code ~ '^[A-Z]{3}$'", name="iata_code_format"),
    )


class Aircraft(Base):
    __tablename__ = "aircraft"

    aircraft_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    registration_number: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint("char_length(model) BETWEEN 1 AND 80", name="model_len"),
        CheckConstraint(
            "registration_number ~ '^[A-Z0-9-]{2,20}$'", name="registration_number_format"
        ),
        CheckConstraint("capacity > 0", name="capacity"),
    )


class ServiceClass(Base):
    __tablename__ = "service_classes"

    service_class_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 40", name="name_len"),
        CheckConstraint("char_length(description) <= 500", name="description_len"),
    )


class TicketTemplate(Base):
    __tablename__ = "ticket_templates"

    template_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    service_class_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("service_classes.service_class_id", **RESTRICT), nullable=False
    )
    template_name: Mapped[str] = mapped_column(Text, nullable=False)
    baggage_kg: Mapped[int] = mapped_column(Integer, nullable=False)
    refundable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    changeable: Mapped[bool] = mapped_column(Boolean, nullable=False)

    service_class: Mapped["ServiceClass"] = relationship()

    __table_args__ = (
        UniqueConstraint("service_class_id", "template_name"),
        CheckConstraint("char_length(template_name) BETWEEN 1 AND 80", name="template_name_len"),
        CheckConstraint("baggage_kg >= 0", name="baggage_kg"),
    )


class Discount(Base):
    __tablename__ = "discounts"

    discount_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    discount_type: Mapped[str] = mapped_column(Text, nullable=False)
    discount_value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    start_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 80", name="name_len"),
        CheckConstraint("discount_type IN ('percent', 'fixed')", name="discount_type"),
        CheckConstraint(
            "(discount_type = 'percent' AND discount_value > 0 AND discount_value <= 100) "
            "OR (discount_type = 'fixed' AND discount_value > 0)",
            name="discount_value",
        ),
        CheckConstraint("end_date > start_date", name="dates"),
    )


class Flight(Base):
    __tablename__ = "flights"

    flight_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    flight_number: Mapped[str] = mapped_column(Text, nullable=False)
    departure_airport_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("airports.airport_id", **RESTRICT), nullable=False
    )
    arrival_airport_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("airports.airport_id", **RESTRICT), nullable=False
    )
    aircraft_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("aircraft.aircraft_id", **RESTRICT), nullable=False
    )
    departure_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    arrival_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    departure_airport: Mapped["Airport"] = relationship(
        foreign_keys="[Flight.departure_airport_id]"
    )
    arrival_airport: Mapped["Airport"] = relationship(foreign_keys="[Flight.arrival_airport_id]")
    aircraft: Mapped["Aircraft"] = relationship()

    __table_args__ = (
        UniqueConstraint("flight_number", "departure_time"),
        CheckConstraint("flight_number ~ '^[A-Z]{2}[0-9]{1,4}$'", name="flight_number_format"),
        CheckConstraint("arrival_time > departure_time", name="time_order"),
        CheckConstraint("departure_airport_id <> arrival_airport_id", name="distinct_airports"),
        ExcludeConstraint(
            ("aircraft_id", "="),
            (func.tstzrange(departure_time, arrival_time), "&&"),
            name="aircraft_no_overlap",
            using="gist",
        ),
        Index("ix_flights_departure_airport_id", "departure_airport_id"),
        Index("ix_flights_arrival_airport_id", "arrival_airport_id"),
    )


class FlightFare(Base):
    __tablename__ = "flight_fares"

    flight_fare_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    flight_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("flights.flight_id", **CASCADE), nullable=False
    )
    template_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("ticket_templates.template_id", **RESTRICT), nullable=False
    )
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    available_seats: Mapped[int] = mapped_column(Integer, nullable=False)

    flight: Mapped["Flight"] = relationship()
    template: Mapped["TicketTemplate"] = relationship()

    __table_args__ = (
        UniqueConstraint("flight_id", "template_id"),
        UniqueConstraint("flight_fare_id", "flight_id"),
        CheckConstraint("price >= 0", name="price"),
        CheckConstraint("available_seats >= 0", name="available_seats"),
    )


class FareDiscount(Base):
    __tablename__ = "fare_discounts"

    flight_fare_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("flight_fares.flight_fare_id", **CASCADE), primary_key=True
    )
    discount_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("discounts.discount_id", **CASCADE), primary_key=True
    )

    fare: Mapped["FlightFare"] = relationship()
    discount: Mapped["Discount"] = relationship()

    __table_args__ = (Index("ix_fare_discounts_discount_id", "discount_id"),)


class PriceHistory(Base):
    __tablename__ = "price_history"

    price_history_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    flight_fare_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("flight_fares.flight_fare_id", **CASCADE), nullable=False, index=True
    )
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (CheckConstraint("price >= 0", name="price"),)


class Passenger(Base):
    __tablename__ = "passengers"

    passenger_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    first_name: Mapped[str] = mapped_column(Text, nullable=False)
    last_name: Mapped[str] = mapped_column(Text, nullable=False)
    passport_number: Mapped[str] = mapped_column(Text, nullable=False, unique=True)

    __table_args__ = (
        CheckConstraint("char_length(first_name) BETWEEN 1 AND 60", name="first_name_len"),
        CheckConstraint("char_length(last_name) BETWEEN 1 AND 60", name="last_name_len"),
        CheckConstraint("passport_number ~ '^[0-9]{10}$'", name="passport_number_format"),
    )


class Booking(Base):
    __tablename__ = "bookings"

    booking_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    booking_code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)

    tickets: Mapped[list["Ticket"]] = relationship(back_populates="booking")
    payment: Mapped["Payment | None"] = relationship(back_populates="booking", uselist=False)

    __table_args__ = (
        CheckConstraint("booking_code ~ '^[A-Z0-9]{6}$'", name="booking_code_format"),
        CheckConstraint("status IN ('pending', 'paid', 'cancelled')", name="status"),
        # Список броней «сначала новые»: страница ключей читается в порядке индекса.
        Index("ix_bookings_created_at", "created_at"),
    )


class Payment(Base):
    __tablename__ = "payments"

    payment_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    booking_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bookings.booking_id", **RESTRICT), nullable=False, unique=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    method: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    external_ref: Mapped[str | None] = mapped_column(Text)

    booking: Mapped["Booking"] = relationship(back_populates="payment")

    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount"),
        CheckConstraint("method IS NULL OR method IN ('card', 'sbp')", name="method"),
        CheckConstraint(
            "status IN ('pending', 'succeeded', 'refunded', 'cancelled')", name="status"
        ),
        CheckConstraint(
            "external_ref IS NULL OR char_length(external_ref) BETWEEN 1 AND 64",
            name="external_ref_len",
        ),
        CheckConstraint(
            "(status = 'pending' AND paid_at IS NULL AND refunded_at IS NULL) "
            "OR (status = 'succeeded' AND paid_at IS NOT NULL AND refunded_at IS NULL) "
            "OR (status = 'refunded' AND paid_at IS NOT NULL AND refunded_at IS NOT NULL) "
            "OR (status = 'cancelled' AND paid_at IS NULL AND refunded_at IS NULL)",
            name="timestamps",
        ),
    )


class Ticket(Base):
    __tablename__ = "tickets"

    ticket_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    booking_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bookings.booking_id", **RESTRICT), nullable=False, index=True
    )
    passenger_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("passengers.passenger_id", **RESTRICT), nullable=False, index=True
    )
    flight_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    flight_fare_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    seat_number: Mapped[str] = mapped_column(Text, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)

    passenger: Mapped["Passenger"] = relationship()
    booking: Mapped["Booking"] = relationship(back_populates="tickets")
    flight: Mapped["Flight"] = relationship()
    flight_fare: Mapped["FlightFare"] = relationship()

    __table_args__ = (
        ForeignKeyConstraint(["flight_id"], ["flights.flight_id"], **RESTRICT),
        ForeignKeyConstraint(
            ["flight_fare_id", "flight_id"],
            ["flight_fares.flight_fare_id", "flight_fares.flight_id"],
            **RESTRICT,
        ),
        ForeignKeyConstraint(
            ["flight_fare_id", "discount_id"],
            ["fare_discounts.flight_fare_id", "fare_discounts.discount_id"],
            **RESTRICT,
        ),
        CheckConstraint("seat_number ~ '^[1-9][0-9]{0,2}[A-F]$'", name="seat_number_format"),
        CheckConstraint("price >= 0", name="price"),
        CheckConstraint(
            "discount_amount >= 0 AND discount_amount <= price", name="discount_amount"
        ),
        CheckConstraint(
            "status IN ('reserved', 'issued', 'refunded', 'cancelled')", name="status"
        ),
        Index(
            "tickets_active_seat_uq",
            "flight_id",
            "seat_number",
            unique=True,
            postgresql_where=text("status IN ('reserved', 'issued')"),
        ),
    )


class AuditLog(Base):
    """Журнал изменений. Приложение читает его и никогда не пишет напрямую."""

    __tablename__ = "audit_log"

    audit_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    row_pk: Mapped[int] = mapped_column(BigInteger, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    changed_data: Mapped[dict] = mapped_column(JSONB, nullable=False)

    __table_args__ = (
        CheckConstraint("operation IN ('INSERT', 'UPDATE', 'DELETE')", name="operation"),
        # История одной записи: строки журнала отбираются по паре «таблица, ключ».
        Index("ix_audit_log_record", "table_name", "row_pk"),
    )
