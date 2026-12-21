"""Брони: создание, оплата, отмена, список."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import Input, Page

SEAT = r"^[1-9][0-9]{0,2}[A-F]$"
PASSPORT = r"^[0-9]{10}$"


class PassengerIn(Input):
    seat: str = Field(
        pattern=SEAT, description="Ряд и буква A–F, без ведущих нулей", examples=["12A"]
    )
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    passport_number: str = Field(pattern=PASSPORT, description="Десять цифр")


class BookingCreate(Input):
    flight_fare_id: int = Field(description="Тариф, по которому покупаются билеты")
    discount_id: int | None = Field(default=None, description="Скидка, привязанная к тарифу")
    passengers: list[PassengerIn] = Field(min_length=1, max_length=9)

    @model_validator(mode="after")
    def people_and_seats_do_not_repeat(self) -> "BookingCreate":
        for field in ("seat", "passport_number"):
            values = [getattr(passenger, field) for passenger in self.passengers]
            if len(set(values)) != len(values):
                raise ValueError(f"Значения {field} в запросе повторяются")
        return self


class PayRequest(Input):
    method: Literal["card", "sbp"] = Field(description="Способ оплаты: карта или СБП")
    external_ref: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Номер операции платёжной системы",
    )


class PassengerOut(BaseModel):
    first_name: str
    last_name: str
    passport_number: str


class TicketOut(BaseModel):
    ticket_id: int
    passenger: PassengerOut
    seat_number: str
    price: Decimal
    discount_amount: Decimal
    status: str


class PaymentOut(BaseModel):
    amount: Decimal
    method: str | None
    status: str
    paid_at: datetime | None
    refunded_at: datetime | None
    external_ref: str | None


class BookingOut(BaseModel):
    booking_code: str
    status: str
    created_at: datetime
    tickets: list[TicketOut]
    payment: PaymentOut


class BookingFilter(Input):
    """Фильтр, сортировка и страница списка броней. Поля сортировки — только перечисленные."""

    status: Literal["pending", "paid", "cancelled"] | None = None
    payment_status: Literal["pending", "succeeded", "refunded", "cancelled"] | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    sort: Literal[
        "created_at", "total_amount", "ticket_count", "status", "booking_code"
    ] = "created_at"
    order: Literal["asc", "desc"] = "desc"
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class BookingSummary(BaseModel):
    """Строка представления v_booking_summary: бронь с билетами и оплатой."""

    booking_id: int
    booking_code: str
    created_at: datetime
    status: str
    ticket_count: int
    issued_count: int
    total_amount: Decimal
    flight_numbers: str | None
    payment_status: str | None
    payment_method: str | None
    paid_at: datetime | None
    refunded_at: datetime | None


class AuditEntry(BaseModel):
    """Запись журнала: что сделали со строкой таблицы и что изменилось."""

    changed_at: datetime
    table_name: str
    operation: str
    row_pk: int
    changed_data: dict


BookingPage = Page[BookingSummary]
