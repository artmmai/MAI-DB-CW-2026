"""CRUD справочников: по одному набору операций на каждый.

Все пять справочников устроены одинаково, поэтому роутер собирает фабрика:
меняются таблица, схема данных, имя ключа, адреса и сообщение «не найдено».
"""

from fastapi import APIRouter, status
from sqlalchemy import Table

from app.api.deps import EngineDep
from app.db import models
from app.db.errors import not_found
from app.schemas.catalogs import (
    AircraftData,
    AirportData,
    DiscountData,
    ServiceClassData,
    TemplateData,
)
from app.schemas.common import ErrorResponse, Input, partial, with_id
from app.services.catalogs import delete_row, get_row, insert_row, list_rows, update_row

ERRORS = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse, "description": "Запись уже есть или на неё ссылаются"},
}


def catalog_router(
    table: Table,
    data: type[Input],
    id_name: str,
    prefix: str,
    tag: str,
    missing: str,
) -> APIRouter:
    patch = partial(data)
    out = with_id(data, id_name)
    router = APIRouter(prefix=prefix, tags=[tag], responses=ERRORS)

    @router.get("", response_model=list[out], summary=f"Список: {tag}")
    def list_items(engine: EngineDep) -> list[dict]:
        return list_rows(engine, table)

    @router.post(
        "", response_model=out, status_code=status.HTTP_201_CREATED, summary=f"Добавить: {tag}"
    )
    def create_item(payload: data, engine: EngineDep) -> dict:
        return insert_row(engine, table, payload.model_dump())

    @router.get("/{item_id}", response_model=out, summary=f"Прочитать: {tag}")
    def get_item(item_id: int, engine: EngineDep) -> dict:
        row = get_row(engine, table, item_id)
        if row is None:
            raise not_found(missing)
        return row

    @router.patch("/{item_id}", response_model=out, summary=f"Изменить: {tag}")
    def patch_item(item_id: int, payload: patch, engine: EngineDep) -> dict:
        row = update_row(engine, table, item_id, payload.model_dump(exclude_unset=True))
        if row is None:
            raise not_found(missing)
        return row

    @router.delete(
        "/{item_id}", status_code=status.HTTP_204_NO_CONTENT, summary=f"Удалить: {tag}"
    )
    def delete_item(item_id: int, engine: EngineDep) -> None:
        if not delete_row(engine, table, item_id):
            raise not_found(missing)

    return router


def routers() -> list[APIRouter]:
    specs = [
        (
            models.Airport.__table__,
            AirportData,
            "airport_id",
            "/api/airports",
            "Аэропорты",
            "Аэропорт не найден",
        ),
        (
            models.Aircraft.__table__,
            AircraftData,
            "aircraft_id",
            "/api/aircraft",
            "Самолёты",
            "Самолёт не найден",
        ),
        (
            models.ServiceClass.__table__,
            ServiceClassData,
            "service_class_id",
            "/api/service-classes",
            "Классы обслуживания",
            "Класс обслуживания не найден",
        ),
        (
            models.TicketTemplate.__table__,
            TemplateData,
            "template_id",
            "/api/ticket-templates",
            "Шаблоны тарифов",
            "Шаблон тарифа не найден",
        ),
        (
            models.Discount.__table__,
            DiscountData,
            "discount_id",
            "/api/discounts",
            "Скидки",
            "Скидка не найдена",
        ),
    ]
    return [catalog_router(*spec) for spec in specs]
