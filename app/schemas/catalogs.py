"""Справочники: аэропорты, самолёты, классы обслуживания, шаблоны тарифов, скидки.

Для каждого справочника описаны только данные. Схема частичного обновления
(все поля необязательны) и схема ответа (данные и ключ) строятся из неё.
Ограничения повторяют CHECK-ограничения базы, чтобы отказ приходил с именем поля.
"""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import Input, partial, with_id


class AirportData(Input):
    name: str = Field(min_length=1, max_length=120, examples=["Шереметьево"])
    city: str = Field(min_length=1, max_length=80, examples=["Москва"])
    iata_code: str = Field(pattern=r"^[A-Z]{3}$", description="Код ИАТА", examples=["SVO"])


class AircraftData(Input):
    model: str = Field(min_length=1, max_length=80, examples=["Airbus A320"])
    registration_number: str = Field(pattern=r"^[A-Z0-9-]{2,20}$", examples=["VP-BLL"])
    capacity: int = Field(gt=0, description="Вместимость: задаёт компоновку кресел", examples=[180])


class ServiceClassData(Input):
    name: str = Field(min_length=1, max_length=40, examples=["Эконом"])
    description: str = Field(min_length=1, max_length=500)


class TemplateData(Input):
    service_class_id: int
    template_name: str = Field(min_length=1, max_length=80, examples=["Эконом Гибкий"])
    baggage_kg: int = Field(ge=0, description="Норма бесплатного багажа, кг", examples=[20])
    refundable: bool = Field(description="Допускает ли тариф возврат")
    changeable: bool = Field(description="Допускает ли тариф обмен")


class DiscountData(Input):
    name: str = Field(min_length=1, max_length=80, examples=["Ранняя покупка"])
    discount_type: Literal["percent", "fixed"] = Field(
        description="Процент от цены или сумма в рублях"
    )
    discount_value: Decimal = Field(gt=0, max_digits=12, decimal_places=2, examples=["10.00"])
    start_date: datetime
    end_date: datetime

    @model_validator(mode="after")
    def value_and_dates_are_sane(self) -> "DiscountData":
        if self.discount_type == "percent" and self.discount_value > 100:
            raise ValueError("Процентная скидка не бывает больше 100")
        if self.end_date <= self.start_date:
            raise ValueError("Дата окончания должна быть позже даты начала")
        return self


AirportUpdate = partial(AirportData)
AirportOut = with_id(AirportData, "airport_id")
AircraftUpdate = partial(AircraftData)
AircraftOut = with_id(AircraftData, "aircraft_id")
ServiceClassUpdate = partial(ServiceClassData)
ServiceClassOut = with_id(ServiceClassData, "service_class_id")
TemplateUpdate = partial(TemplateData)
TemplateOut = with_id(TemplateData, "template_id")
DiscountUpdate = partial(DiscountData)
DiscountOut = with_id(DiscountData, "discount_id")
