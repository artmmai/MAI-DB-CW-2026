"""Отчёты: именованные SQL-запросы из sql/queries."""

from fastapi import APIRouter, Request, status

from app.api.deps import EngineDep
from app.db.errors import not_found
from app.schemas.common import ErrorResponse
from app.schemas.reports import ReportInfo, ReportOut
from app.services import reports

router = APIRouter(
    prefix="/api/reports",
    tags=["Отчёты"],
    responses={404: {"model": ErrorResponse}},
)


@router.get("", response_model=list[ReportInfo], summary="Отчёты и их параметры")
def list_reports() -> list[dict]:
    return reports.describe()


@router.post(
    "/refresh", status_code=status.HTTP_204_NO_CONTENT, summary="Пересчитать аналитику"
)
def refresh_analytics(engine: EngineDep) -> None:
    """Обновляет mv_route_revenue — источник отчёта «Топ маршрутов по месяцам»."""
    reports.refresh(engine)


@router.get("/{key}", response_model=ReportOut, summary="Выполнить отчёт")
def run_report(key: str, request: Request, engine: EngineDep) -> dict:
    """Параметры передаются строкой запроса; их состав — в списке отчётов."""
    if key not in reports.REPORTS:
        raise not_found("Отчёт не найден")
    params = reports.checked(key, dict(request.query_params))
    return {
        "key": key,
        "title": reports.REPORTS[key].title,
        "parameters": params.model_dump(mode="json"),
        "rows": reports.execute(engine, key, params),
    }
