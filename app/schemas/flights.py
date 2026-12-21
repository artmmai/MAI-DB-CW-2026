"""Расписание и тарифы."""

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import Input, partial


class FlightData(Input):
    flight_number: str = Field(pattern=r"^[A-Z]{2}[0-9]{1,4}$", examples=["SU1234"])
    departure_airport_id: int
    arrival_airport_id: int
    aircraft_id: int
    departure_time: datetime
    arrival_time: datetime

    @model_validator(mode="after")
    def route_and_time_are_sane(self) -> "FlightData":
        if self.departure_airport_id == self.arrival_airport_id:
            raise ValueError("Аэропорты вылета и прилёта совпадают")
        if self.arrival_time <= self.departure_time:
            raise ValueError("Время прилёта должно быть позже времени вылета")
        return self


class FlightOut(FlightData):
    flight_id: int
    departure_iata: str
    arrival_iata: str


FlightUpdate = partial(FlightData)


class SeatOut(BaseModel):
    """Место в компоновке самолёта и признак занятости."""

    seat_number: str
    taken: bool


class FareOffer(BaseModel):
    """Рейс с тарифом, по которому есть места: строка поиска."""

    flight_id: int
    flight_number: str
    departure_iata: str
    arrival_iata: str
    departure_time: datetime
    arrival_time: datetime
    flight_fare_id: int
    service_class: str
    template_name: str
    price: Decimal
    available_seats: int


class FlightFilter(Input):
    departure_iata: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    arrival_iata: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    date_from: date | None = None
    date_to: date | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=20, ge=1, le=100)


class FareData(Input):
    template_id: int
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2, examples=["5000.00"])
    available_seats: int = Field(ge=0, description="Запас мест по тарифу")


class FareOut(FareData):
    flight_fare_id: int
    flight_id: int
    template_name: str
    service_class: str
    refundable: bool


# Смена цены пишется в историю триггером: приложению достаточно обновить поле.
FarePatch = partial(FareData)
