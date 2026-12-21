"""Точка входа приложения: FastAPI с роутерами и единым видом отказа."""

from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api import bookings, catalogs, flights, reports
from app.api.deps import EngineDep
from app.db.errors import DomainError, InvalidInput
from app.web.pages import router as pages

app = FastAPI(
    title="Airbooking",
    version="0.2.0",
    description=(
        "Система бронирования авиабилетов — курсовой проект по дисциплине "
        "«Базы данных».<p>Отказ возвращается телом <code>{code, detail}</code>: "
        "<code>code</code> разбирает программа, <code>detail</code> читает человек."
    ),
)
for router in (
    *catalogs.routers(),
    flights.router,
    flights.fares,
    bookings.router,
    reports.router,
    pages,  # HTML-страницы: в контракт API не входят
):
    app.include_router(router)
app.mount(
    "/static",
    StaticFiles(directory=Path(__file__).resolve().parent / "static"),
    name="static",
)


@app.exception_handler(DomainError)
def on_domain_error(request: Request, error: DomainError) -> JSONResponse:
    """Отказ базы с известным кодом: статус HTTP и сообщение клиенту."""
    return JSONResponse(
        status_code=error.status_code, content={"code": error.code, "detail": error.message}
    )


@app.exception_handler(InvalidInput)
async def on_invalid_input(request: Request, error: InvalidInput) -> JSONResponse:
    """Ошибка связей полей выглядит как любая другая ошибка проверки: 422 со списком."""
    return await request_validation_exception_handler(
        request, RequestValidationError(error.errors)
    )


@app.get("/health", summary="Проверка готовности сервиса")
def health(engine: EngineDep):
    """Приложение живо и подключено к базе прикладной ролью."""
    try:
        with engine.connect() as conn:
            db_user, version_num = conn.execute(
                text("SELECT current_user, current_setting('server_version_num')::int")
            ).one()
    except DBAPIError:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "unavailable"},
        )
    return {"status": "ok", "db_user": db_user, "postgres_major": version_num // 10_000}
