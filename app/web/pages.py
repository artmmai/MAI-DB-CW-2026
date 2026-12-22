"""Страницы интерфейса. Каждая вызывает те же сервисы, что и REST API, но отвечает HTML.

Адреса страниц не входят в контракт API: OpenAPI описывает только /api.
"""

from datetime import datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import Field

from app.api.deps import EngineDep
from app.db import models
from app.db.errors import DomainError, InvalidInput
from app.schemas.bookings import BookingCreate, BookingFilter, PayRequest
from app.schemas.common import Input
from app.schemas.flights import FarePatch, FlightFilter
from app.schemas.reports import FlightSearchParams
from app.services import bookings, catalogs, flights, reports
from app.web.labels import CATALOGS, COLUMNS
from app.web.toolkit import (
    MOSCOW,
    cell,
    money,
    page,
    query,
    redirected,
    refused,
    submitted,
    validated,
)

router = APIRouter(include_in_schema=False)

AIRPORTS = models.Airport.__table__
PASSENGER_FIELDS = ("seat", "first_name", "last_name", "passport_number")
SEARCH_FIELDS = ("departure_iata", "arrival_iata", "date", "passengers")
FARE_CHANGES = {"template_id": "шаблон №", "price": "цена", "available_seats": "запас мест"}
REPORT_DATES = timedelta(days=60)  # период, который предлагается отчётам по умолчанию
REPORT_FIELDS = {
    "departure_iata": ("Аэропорт вылета", "text"),
    "arrival_iata": ("Аэропорт прилёта", "text"),
    "date": ("Дата вылета", "date"),
    "date_from": ("С даты", "date"),
    "date_to": ("По дату", "date"),
    "passengers": ("Пассажиров", "number"),
    "top": ("Маршрутов в месяце", "number"),
    "max_load_percent": ("Загрузка не выше, %", "number"),
    "older_than_minutes": ("Не оплачены дольше, минут", "number"),
    "flight_fare_id": ("Тариф №", "number"),
    "min_flights": ("Не меньше перелётов", "number"),
    "passport_number": ("Паспорт", "text"),
}


class BookingStart(Input):
    """Открытие формы бронирования: тариф и число пассажиров."""

    flight_fare_id: int
    passengers: int = Field(default=1, ge=1, le=9)


# ===== Поиск и бронирование =====


@router.get("/", name="index")
def index(request: Request, engine: EngineDep) -> HTMLResponse:
    """Главная страница — форма поиска рейсов."""
    return page(request, "search.html", airports=_airports(engine), form=_search_form({}))


@router.get("/search", name="search")
def search(request: Request, engine: EngineDep) -> HTMLResponse:
    """Рейсы на маршрут и дату с тарифами, где хватает мест на всю компанию."""
    sent = query(request)
    params, errors = validated(FlightSearchParams, sent)
    if params is None:
        return page(
            request,
            "search.html",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            airports=_airports(engine),
            form=_search_form(sent),
            errors=errors,
            error="Проверьте поля поиска",
        )
    offers = flights.search(engine, params)
    # Почему предложений может не быть: рейсов не было, они уже отправились или не хватило мест
    total, upcoming = (0, 0) if offers else flights.on_route(engine, params)
    return page(
        request,
        "search.html",
        airports=_airports(engine),
        form=params.model_dump(mode="json"),
        offers=offers,
        total=total,
        upcoming=upcoming,
        schedule=_link(
            request,
            "schedule",
            {"departure_iata": params.departure_iata, "arrival_iata": params.arrival_iata},
        ),
    )


@router.get("/book", name="booking_form")
def booking_form(request: Request, engine: EngineDep) -> HTMLResponse:
    """Форма бронирования: по пассажиру на строку, место — из свободных."""
    start, _ = validated(BookingStart, query(request))
    if start is None:
        return _invalid(request, "Проверьте параметры формы бронирования")
    fare = flights.get_fare(engine, start.flight_fare_id)
    if fare is None:
        return _missing(request, "Тариф не найден")
    return _booking_form(request, engine, fare, [{} for _ in range(start.passengers)])


@router.post("/book", name="web_create_booking")
async def create_booking(request: Request, engine: EngineDep) -> HTMLResponse:
    """Создаёт бронь. Отказ — снова форма с пояснением; введённое сохраняется."""
    data = await _booking_data(request)
    payload, errors = validated(BookingCreate, data)
    if payload is None:
        return _refused_booking(request, engine, data, *invalid(errors))
    try:
        booking = bookings.book(engine, payload)
    except (DomainError, InvalidInput) as error:
        return _refused_booking(request, engine, data, *refused(error))
    return redirected(
        f"Бронь {booking.booking_code} создана. Она ждёт оплаты.",
        request.url_for("booking_card", code=booking.booking_code),
    )


async def _booking_data(request: Request) -> dict:
    """Данные формы в виде тела POST /api/bookings: пассажир собирается из полей,
    которые повторяются в каждой строке таблицы."""
    form = await submitted(request)
    columns = [form.getlist(name) for name in PASSENGER_FIELDS]
    # В браузере в каждой строке есть все поля. В чужом запросе их может не быть:
    # недостающие считаются пустыми — и форму отвергает проверка, а не сбой.
    rows = max(map(len, columns), default=0)
    columns = [column + [""] * (rows - len(column)) for column in columns]
    return {
        "flight_fare_id": form.get("flight_fare_id"),
        "discount_id": form.get("discount_id") or None,
        "passengers": [
            dict(zip(PASSENGER_FIELDS, row, strict=True))
            for row in zip(*columns, strict=True)
        ],
    }


def invalid(errors: dict) -> tuple[str, int, dict]:
    """Ошибки проверки формы без сообщения сервиса: общий текст и статус 422."""
    return "Проверьте поля формы", status.HTTP_422_UNPROCESSABLE_CONTENT, errors


def _refused_booking(
    request: Request, engine: EngineDep, data: dict, message: str, status_code: int, errors: dict
) -> HTMLResponse:
    fare_id = data.get("flight_fare_id")
    fare = flights.get_fare(engine, int(fare_id)) if str(fare_id or "").isdigit() else None
    if fare is None:
        return _missing(request, "Тариф не найден")
    return _booking_form(
        request, engine, fare, data["passengers"], message, status_code, errors, data
    )


def _booking_form(
    request: Request,
    engine: EngineDep,
    fare: dict,
    people: list[dict],
    error: str | None = None,
    status_code: int = 200,
    errors: dict | None = None,
    submitted: dict | None = None,
) -> HTMLResponse:
    flight = flights.get_flight(engine, fare["flight_id"])
    seats = flights.seats(engine, fare["flight_id"])
    free = [seat["seat_number"] for seat in seats if not seat["taken"]]
    return page(
        request,
        "booking_form.html",
        status_code,
        flight=flight,
        fare=fare,
        free=free,
        people=people,
        discounts=flights.discounts(engine, fare["flight_fare_id"]),
        chosen=(submitted or {}).get("discount_id"),
        error=error,
        errors=errors or {},
    )


# ===== Брони =====


@router.get("/bookings", name="bookings_list")
def bookings_list(request: Request, engine: EngineDep) -> HTMLResponse:
    """Список броней: фильтр, сортировка и страницы — тот же сервис, что и в API."""
    filters, _ = validated(BookingFilter, query(request))
    if filters is None:
        return _invalid(request, "Проверьте параметры списка")
    items, total = bookings.find(engine, filters)
    kept = _kept(filters, ("page",))  # фильтры и сортировка переходят в ссылки
    return page(
        request,
        "bookings.html",
        items=items,
        total=total,
        filters=filters,
        last=max(1, -(-total // filters.limit)),
        page_link=lambda number: _link(request, "bookings_list", kept, page=number),
        sort_link=lambda column: _sort_link(request, "bookings_list", kept, filters, column),
    )


@router.get("/bookings/{code}", name="booking_card")
def booking_card(request: Request, code: str, engine: EngineDep) -> HTMLResponse:
    """Карточка брони: билеты, платёж, действия и журнал изменений."""
    return _booking_card(request, engine, code)


@router.post("/bookings/{code}/pay", name="web_pay_booking")
async def pay_booking(request: Request, code: str, engine: EngineDep) -> HTMLResponse:
    """Оплата брони, которая ждёт. Отказ — снова карточка с пояснением."""
    data = (await submitted(request)).values()
    payment, errors = validated(PayRequest, data)
    if payment is None:
        return _booking_card(request, engine, code, *invalid(errors), data)
    try:
        bookings.pay(engine, code, payment.method, payment.external_ref)
    except (DomainError, InvalidInput) as error:
        return _booking_card(request, engine, code, *refused(error), data)
    return redirected("Оплата прошла: билеты выданы.", request.url_for("booking_card", code=code))


@router.post("/bookings/{code}/cancel", name="web_cancel_booking")
def cancel_booking(request: Request, code: str, engine: EngineDep) -> HTMLResponse:
    """Отмена: неоплаченная бронь снимается, оплаченная возвращается по возвратному тарифу."""
    try:
        booking = bookings.cancel(engine, code)
    except (DomainError, InvalidInput) as error:
        return _booking_card(request, engine, code, *refused(error))
    returned = booking.payment.status == "refunded"
    outcome = "деньги возвращены" if returned else "места снова в продаже"
    return redirected(f"Бронь отменена: {outcome}.", request.url_for("booking_card", code=code))


def _booking_card(
    request: Request,
    engine: EngineDep,
    code: str,
    message: str | None = None,
    status_code: int = 200,
    errors: dict | None = None,
    form: dict | None = None,
) -> HTMLResponse:
    try:
        booking = bookings.get(engine, code)
        history = bookings.history(engine, code)
    except DomainError as error:
        return _missing(request, error.message, error.status_code)
    return page(
        request,
        "booking.html",
        status_code,
        booking=booking,
        history=history,
        error=message,
        errors=errors or {},
        method=(form or {}).get("method", "card"),
        external_ref=(form or {}).get("external_ref", ""),
    )


# ===== Расписание и тарифы =====


@router.get("/flights", name="schedule")
def schedule(request: Request, engine: EngineDep) -> HTMLResponse:
    return _schedule(request, engine, manager=False)


@router.get("/manager", name="manager")
def manager(request: Request) -> RedirectResponse:
    return RedirectResponse(request.url_for("manager_schedule"), status_code=303)


@router.get("/manager/flights", name="manager_schedule")
def manager_schedule(request: Request, engine: EngineDep) -> HTMLResponse:
    return _schedule(request, engine, manager=True)


def _schedule(request: Request, engine: EngineDep, manager: bool) -> HTMLResponse:
    sent = query(request)
    period = sent.pop("period", "all" if manager else "upcoming")
    if period not in ("upcoming", "past", "all"):
        return _invalid(request, "Проверьте период расписания")
    filters, _ = validated(FlightFilter, sent)
    if filters is None:
        return _invalid(request, "Проверьте параметры расписания")
    items, total = flights.page_of_flights(engine, filters, period)
    statuses = flights.availability(engine, [item["flight_id"] for item in items])
    for item in items:
        item["availability"] = statuses[item["flight_id"]]
    kept = _kept(filters, ("page",)) | {"period": period}
    return page(
        request,
        "flights.html",
        airports=_airports(engine),
        form=_kept(filters, ()) | {"period": period},
        items=items,
        total=total,
        last=max(1, -(-total // filters.limit)),
        manager=manager,
        page_link=lambda number: _link(
            request, "manager_schedule" if manager else "schedule", kept, page=number
        ),
    )


@router.get("/flights/{flight_id}", name="flight_card")
def flight_card(request: Request, flight_id: int, engine: EngineDep) -> HTMLResponse:
    return _flight_card(request, engine, flight_id)


@router.get("/manager/flights/{flight_id}", name="manager_flight_card")
def manager_flight_card(request: Request, flight_id: int, engine: EngineDep) -> HTMLResponse:
    return _flight_card(request, engine, flight_id, manager=True)


@router.post("/fares/{fare_id}", name="change_fare")
async def change_fare(request: Request, fare_id: int, engine: EngineDep) -> HTMLResponse:
    """Смена цены или запаса мест тарифа. Новая цена попадает в историю триггером."""
    fare = flights.get_fare(engine, fare_id)
    if fare is None:
        return _missing(request, "Тариф не найден")
    sent = (await submitted(request)).values()
    patch, errors = validated(FarePatch, sent)
    if patch is None or not patch.model_fields_set:
        errors = errors or {"price": "Укажите новую цену или запас мест"}
        return _flight_card(
            request,
            engine,
            fare["flight_id"],
            *invalid(errors),
            fare["flight_fare_id"],
            manager=True,
        )
    try:
        changed = flights.update_fare(engine, fare_id, patch)
    except (DomainError, InvalidInput) as error:
        return _flight_card(
            request, engine, fare["flight_id"], *refused(error), fare_id, manager=True
        )
    changes = _changes(patch, changed)
    return redirected(
        f"Тариф «{changed['template_name']}» изменён: {changes}.",
        request.url_for("manager_flight_card", flight_id=fare["flight_id"]),
    )


def _changes(patch: FarePatch, fare: dict) -> str:
    """Что изменилось в тарифе: перечисляются только отправленные поля."""
    changed = []
    for name in FARE_CHANGES:
        if name in patch.model_fields_set:
            value = money(fare[name]) if name == "price" else fare[name]
            changed.append(f"{FARE_CHANGES[name]} {value}")
    return ", ".join(changed)


def _flight_card(
    request: Request,
    engine: EngineDep,
    flight_id: int,
    message: str | None = None,
    status_code: int = 200,
    errors: dict | None = None,
    failed: int | None = None,
    manager: bool = False,
) -> HTMLResponse:
    flight = flights.get_flight(engine, flight_id)
    if flight is None:
        return _missing(request, "Рейс не найден")
    fares = flights.fares(engine, flight_id)
    availability = flights.availability(engine, [flight_id])[flight_id]
    context = {
        "flight": flight,
        "fares": fares,
        "rows": _seat_rows(flights.seats(engine, flight_id)),
        "availability": availability,
        "error": message,
        "errors": errors or {},
        "failed": failed,
    }
    if manager:
        context["history"] = {
            fare["flight_fare_id"]: reports.rows(
                engine, "price_dynamics", {"flight_fare_id": fare["flight_fare_id"]}
            )
            for fare in fares
        }
    return page(
        request, "manager_flight.html" if manager else "flight.html", status_code, **context
    )


def _seat_rows(seats: list[dict]) -> list[list[dict]]:
    """Места по рядам — так, как они стоят в салоне."""
    rows: list[list[dict]] = []
    for seat in seats:
        if not rows or rows[-1][-1]["seat_number"][:-1] != seat["seat_number"][:-1]:
            rows.append([])
        rows[-1].append(seat)
    return rows


# ===== Справочники и отчёты =====


@router.get("/catalogs", name="catalogs")
def catalogs_page(request: Request, engine: EngineDep) -> HTMLResponse:
    """Справочники для чтения: изменять их можно через API."""
    tables = [(title, catalogs.list_rows(engine, table)) for table, title in CATALOGS]
    return page(request, "catalogs.html", tables=tables)


@router.get("/reports", name="reports_list")
def reports_list(
    request: Request, message: str | None = None, status_code: int = 200
) -> HTMLResponse:
    """Отчёты с формами параметров."""
    return page(
        request,
        "reports.html",
        status_code,
        reports=[(info, _inputs(info)) for info in reports.describe()],
        error=message,
    )


@router.get("/reports/{key}", name="report_page")
def report_page(request: Request, key: str, engine: EngineDep) -> HTMLResponse:
    """Отчёт с параметрами из формы. Ошибка параметров — снова список с пояснением."""
    if key not in reports.REPORTS:
        return _missing(request, "Отчёт не найден")
    try:
        params = reports.checked(key, query(request))
    except InvalidInput:
        return reports_list(
            request,
            f"Проверьте параметры отчёта «{reports.REPORTS[key].title}»",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    rows = reports.execute(engine, key, params)
    return page(
        request,
        "report.html",
        title=reports.REPORTS[key].title,
        # Параметры, с которыми выполнен отчёт: подпись и значение в привычном виде
        shown=[
            (REPORT_FIELDS.get(name, (COLUMNS.get(name, name),))[0], cell(value, name))
            for name, value in params.model_dump(mode="json").items()
        ],
        columns=list(rows[0]) if rows else [],
        rows=rows,
    )


@router.post("/reports/refresh", name="web_refresh_analytics")
def refresh_analytics(request: Request, engine: EngineDep) -> RedirectResponse:
    """Пересчёт mv_route_revenue — источника отчёта «Топ маршрутов по месяцам»."""
    reports.refresh(engine)
    return redirected(
        "Аналитика пересчитана: отчёт «Топ маршрутов» актуален.",
        request.url_for("reports_list"),
    )


# ===== Общее =====


def _airports(engine) -> list[dict]:
    return catalogs.list_rows(engine, AIRPORTS)


def _search_form(sent: dict) -> dict:
    """Что показать в форме поиска: отправленные значения, а вместо пустых — дата на завтра."""
    tomorrow = (datetime.now(MOSCOW) + timedelta(days=1)).date().isoformat()
    return {"departure_iata": "", "arrival_iata": "", "date": tomorrow, "passengers": 1} | {
        name: sent[name] for name in SEARCH_FIELDS if sent.get(name)
    }


def _inputs(info: dict) -> list[dict]:
    """Поля формы отчёта: подпись, тип поля и значение по умолчанию."""
    today = datetime.now(MOSCOW).date()
    inputs = []
    for parameter in info["parameters"]:
        name = parameter["name"]
        title, kind = REPORT_FIELDS[name]
        if parameter["default"] is not None:
            value = parameter["default"]
        elif name == "date_from":
            value = (today - REPORT_DATES).isoformat()
        elif name == "date":
            value = (today + timedelta(days=1)).isoformat()
        elif kind == "date":
            value = today.isoformat()
        else:
            value = ""
        inputs.append(
            {
                "name": name,
                "title": title,
                "kind": kind,
                "required": parameter["required"],
                "value": value,
            }
        )
    return inputs


def _kept(filters, exclude: tuple[str, ...]) -> dict:
    """Параметры страницы для ссылок: без пустых — иначе в адрес попала бы строка «None»."""
    values = filters.model_dump(mode="json", exclude=set(exclude))
    return {name: value for name, value in values.items() if value is not None}


def _link(request: Request, name: str, kept: dict, **changes) -> str:
    """Адрес страницы name: kept — параметры, которые сохраняются, changes — что меняется."""
    return f"{request.url_for(name)}?{urlencode({**kept, **changes})}"


def _sort_link(request: Request, name: str, kept: dict, filters, column: str) -> str:
    """Ссылка сортировки: тот же столбец в обратном порядке, новый столбец — по возрастанию."""
    turning = filters.sort == column and filters.order == "asc"
    return _link(request, name, kept, sort=column, order="desc" if turning else "asc", page=1)


def _invalid(request: Request, message: str) -> HTMLResponse:
    """Параметры адреса страницы не прошли проверку."""
    return _missing(request, message, status.HTTP_422_UNPROCESSABLE_CONTENT)


def _missing(
    request: Request, message: str, status_code: int = status.HTTP_404_NOT_FOUND
) -> HTMLResponse:
    return page(request, "error.html", status_code, error=message)
