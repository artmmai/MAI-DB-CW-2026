"""Рейсы и тарифы: расписание, поиск, карта мест."""

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import EngineDep
from app.db.errors import not_found
from app.schemas.common import ErrorResponse, Page
from app.schemas.flights import (
    FareData,
    FareOffer,
    FareOut,
    FarePatch,
    FlightData,
    FlightFilter,
    FlightOut,
    FlightUpdate,
    SeatOut,
)
from app.schemas.reports import FlightSearchParams
from app.services import flights

ERRORS = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse, "description": "Самолёт занят или тариф уже существует"},
}
router = APIRouter(prefix="/api/flights", tags=["Рейсы"], responses=ERRORS)
fares = APIRouter(prefix="/api/fares", tags=["Тарифы"], responses=ERRORS)


@router.get("", response_model=Page[FlightOut], summary="Расписание рейсов")
def list_flights(filters: Annotated[FlightFilter, Query()], engine: EngineDep) -> dict:
    """Фильтр по маршруту и датам, сортировка по времени вылета, постранично."""
    items, total = flights.page_of_flights(engine, filters)
    return {"items": items, "total": total, "page": filters.page, "limit": filters.limit}


@router.get("/search", response_model=list[FareOffer], summary="Поиск рейсов с остатком мест")
def search_flights(
    params: Annotated[FlightSearchParams, Query()], engine: EngineDep
) -> list[dict]:
    """Рейсы на маршрут и дату; для каждого — тарифы, где хватает мест на компанию."""
    return flights.search(engine, params)


@router.post(
    "", response_model=FlightOut, status_code=status.HTTP_201_CREATED, summary="Добавить рейс"
)
def create_flight(payload: FlightData, engine: EngineDep) -> dict:
    return flights.create_flight(engine, payload)


@router.get("/{flight_id}", response_model=FlightOut, summary="Рейс")
def get_flight(flight_id: int, engine: EngineDep) -> dict:
    row = flights.get_flight(engine, flight_id)
    if row is None:
        raise not_found("Рейс не найден")
    return row


@router.patch("/{flight_id}", response_model=FlightOut, summary="Изменить рейс")
def update_flight(flight_id: int, payload: FlightUpdate, engine: EngineDep) -> dict:
    row = flights.update_flight(engine, flight_id, payload)
    if row is None:
        raise not_found("Рейс не найден")
    return row


@router.delete(
    "/{flight_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить рейс"
)
def delete_flight(flight_id: int, engine: EngineDep) -> None:
    """Рейс без проданных билетов; тарифы рейса удаляются вместе с ним."""
    if not flights.delete_flight(engine, flight_id):
        raise not_found("Рейс не найден")


@router.get("/{flight_id}/fares", response_model=list[FareOut], summary="Тарифы рейса")
def list_fares(flight_id: int, engine: EngineDep) -> list[dict]:
    return flights.fares(engine, flight_id)


@router.post(
    "/{flight_id}/fares",
    response_model=FareOut,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить тариф к рейсу",
)
def create_fare(flight_id: int, payload: FareData, engine: EngineDep) -> dict:
    return flights.create_fare(engine, flight_id, payload)


@router.get(
    "/{flight_id}/seats", response_model=list[SeatOut], summary="Карта мест рейса"
)
def seat_map(flight_id: int, engine: EngineDep) -> list[dict]:
    """Все места компоновки самолёта и признак занятости."""
    return flights.seats(engine, flight_id)


@fares.get("/{fare_id}", response_model=FareOut, summary="Тариф")
def get_fare(fare_id: int, engine: EngineDep) -> dict:
    row = flights.get_fare(engine, fare_id)
    if row is None:
        raise not_found("Тариф не найден")
    return row


@fares.patch("/{fare_id}", response_model=FareOut, summary="Изменить тариф")
def update_fare(fare_id: int, payload: FarePatch, engine: EngineDep) -> dict:
    """Смена цены попадает в историю: отчёт «Динамика цены тарифа»."""
    row = flights.update_fare(engine, fare_id, payload)
    if row is None:
        raise not_found("Тариф не найден")
    return row


@fares.delete("/{fare_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить тариф")
def delete_fare(fare_id: int, engine: EngineDep) -> None:
    """Тариф без проданных билетов."""
    if not flights.delete_fare(engine, fare_id):
        raise not_found("Тариф не найден")
