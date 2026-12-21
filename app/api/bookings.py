"""Брони: создание, список, оплата, отмена."""

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import EngineDep
from app.schemas.bookings import (
    BookingCreate,
    BookingFilter,
    BookingOut,
    BookingPage,
    PayRequest,
)
from app.schemas.common import ErrorResponse
from app.services import bookings

router = APIRouter(
    prefix="/api/bookings",
    tags=["Брони"],
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Конфликт с текущим состоянием"},
    },
)


@router.post(
    "",
    response_model=BookingOut,
    status_code=status.HTTP_201_CREATED,
    summary="Забронировать места",
)
def create_booking(payload: BookingCreate, engine: EngineDep) -> dict:
    """Бронь получает статус pending: билеты reserved, платёж pending, места списаны."""
    return bookings.book(engine, payload)


@router.get(
    "", response_model=BookingPage, summary="Список броней: фильтр, сортировка, страница"
)
def list_bookings(
    filters: Annotated[BookingFilter, Query()], engine: EngineDep
) -> dict:
    items, total = bookings.find(engine, filters)
    return {"items": items, "total": total, "page": filters.page, "limit": filters.limit}


@router.get("/{code}", response_model=BookingOut, summary="Бронь с билетами и платежом")
def get_booking(code: str, engine: EngineDep) -> dict:
    return bookings.get(engine, code)


@router.post("/{code}/pay", response_model=BookingOut, summary="Оплатить бронь")
def pay_booking(code: str, payload: PayRequest, engine: EngineDep) -> dict:
    """Только для брони в статусе pending."""
    return bookings.pay(engine, code, payload.method, payload.external_ref)


@router.post("/{code}/cancel", response_model=BookingOut, summary="Отменить бронь")
def cancel_booking(code: str, engine: EngineDep) -> dict:
    """Неоплаченная бронь отменяется, оплаченная — возвращается по возвратному тарифу."""
    return bookings.cancel(engine, code)
