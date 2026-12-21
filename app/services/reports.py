"""Именованные запросы из sql/queries: по файлу на отчёт.

SQL-запросы хранятся отдельно от Python-кода и доступны для выполнения в psql.
Модели параметров проверяют значения до обращения к базе.
"""

from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, text

from app.db.errors import InvalidInput
from app.db.session import unit_of_work
from app.schemas.reports import (
    FlightSearchParams,
    FrequentFlyersParams,
    NoParams,
    PassengerHistoryParams,
    PeriodParams,
    PriceDynamicsParams,
    TopRoutesParams,
    UnderloadedParams,
    UnpaidBookingsParams,
)

QUERIES = Path(__file__).resolve().parents[2] / "sql" / "queries"


@dataclass(frozen=True)
class Report:
    key: str
    title: str
    params: type[BaseModel]


REPORTS: dict[str, Report] = {
    "flight_search": Report(
        "flight_search", "Поиск рейсов с остатком мест", FlightSearchParams
    ),
    "underloaded_flights": Report(
        "underloaded_flights", "Недозагруженные рейсы", UnderloadedParams
    ),
    "top_routes": Report("top_routes", "Топ маршрутов по месяцам", TopRoutesParams),
    "unpaid_bookings": Report(
        "unpaid_bookings", "Брони без оплаты", UnpaidBookingsParams
    ),
    "unused_discounts": Report("unused_discounts", "Неиспользованные скидки", NoParams),
    "price_dynamics": Report(
        "price_dynamics", "Динамика цены тарифа", PriceDynamicsParams
    ),
    "revenue_running_total": Report(
        "revenue_running_total", "Выручка нарастающим итогом", PeriodParams
    ),
    "sales_by_route": Report("sales_by_route", "Продажи по маршрутам", PeriodParams),
    "demand_by_class": Report(
        "demand_by_class", "Спрос по классам обслуживания", PeriodParams
    ),
    "frequent_flyers": Report(
        "frequent_flyers", "Постоянные пассажиры", FrequentFlyersParams
    ),
    "passenger_history": Report(
        "passenger_history", "История перелётов пассажира", PassengerHistoryParams
    ),
}


def describe() -> list[dict]:
    """Отчёты с параметрами: для списка и документации."""
    return [
        {"key": report.key, "title": report.title, "parameters": _parameters(report.params)}
        for report in REPORTS.values()
    ]


def checked(key: str, raw: dict) -> BaseModel:
    """Параметры отчёта после проверки. Ошибка — как у FastAPI, с адресом поля в query."""
    try:
        return REPORTS[key].params.model_validate(raw)
    except ValidationError as error:
        raise InvalidInput(
            [{**item, "loc": ("query", *item["loc"])} for item in error.errors()]
        ) from error


def execute(engine: Engine, key: str, params: BaseModel) -> list[dict]:
    with engine.connect() as conn:
        result = conn.execute(text(_sql(key)), params.model_dump())
    return [_plain(row) for row in result.mappings()]


def rows(engine: Engine, key: str, raw: dict) -> list[dict]:
    """Проверить параметры и выполнить запрос."""
    return execute(engine, key, checked(key, raw))


def refresh(engine: Engine) -> None:
    """Пересчитывает mv_route_revenue — источник отчёта «Топ маршрутов по месяцам»."""
    with unit_of_work(engine) as conn:
        conn.execute(text("SELECT refresh_analytics()"))


def _parameters(model: type[BaseModel]) -> list[dict]:
    return [
        {"name": name, "required": field.is_required(), "default": _default(field)}
        for name, field in model.model_fields.items()
    ]


def _default(field) -> object:
    return None if field.is_required() else field.default


def _plain(row) -> dict:
    """Деньги — строками: numeric не должен превращаться в float на пути к JSON."""
    return {
        name: str(value) if isinstance(value, Decimal) else value
        for name, value in row.items()
    }


@cache
def _sql(key: str) -> str:
    return (QUERIES / f"{key}.sql").read_text(encoding="utf-8")
