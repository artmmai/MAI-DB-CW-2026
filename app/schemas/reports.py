"""Отчёты: параметры каждого запроса из sql/queries и тело ответа."""

from datetime import date as Date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import Input

IATA = r"^[A-Z]{3}$"
PASSPORT = r"^[0-9]{10}$"


class NoParams(Input):
    """Отчёт без параметров."""


class FlightSearchParams(Input):
    departure_iata: str = Field(pattern=IATA)
    arrival_iata: str = Field(pattern=IATA)
    date: Date = Field(description="Дата вылета")  # тип переименован: имя поля совпадает
    passengers: int = Field(default=1, ge=1, le=9)


class PeriodParams(Input):
    date_from: Date
    date_to: Date

    @model_validator(mode="after")
    def period_is_not_empty(self) -> "PeriodParams":
        if self.date_to < self.date_from:
            raise ValueError("date_to не может быть раньше date_from")
        return self


class UnderloadedParams(PeriodParams):
    max_load_percent: Decimal = Field(default=30, gt=0, le=100, description="Порог загрузки, %")


class TopRoutesParams(PeriodParams):
    top: int = Field(default=3, ge=1, le=20, description="Сколько маршрутов включать в месяц")


class UnpaidBookingsParams(Input):
    older_than_minutes: int = Field(default=30, ge=0, le=10_080)


class PriceDynamicsParams(Input):
    flight_fare_id: int


class FrequentFlyersParams(PeriodParams):
    min_flights: int = Field(default=2, ge=1, description="Минимум оплаченных перелётов")


class PassengerHistoryParams(Input):
    passport_number: str = Field(pattern=PASSPORT, description="Серия и номер паспорта: 10 цифр")


class ReportParameter(BaseModel):
    name: str
    required: bool
    default: str | int | Decimal | None = None


class ReportInfo(BaseModel):
    key: str
    title: str
    parameters: list[ReportParameter]


class ReportOut(BaseModel):
    key: str
    title: str
    parameters: dict[str, Any]
    rows: list[dict[str, Any]]
