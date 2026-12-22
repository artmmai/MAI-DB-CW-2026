"""Расписание: рейсы, тарифы, карта мест."""

from datetime import timedelta

from pydantic import ValidationError
from sqlalchemy import Engine, bindparam, func, insert, select, text

from app.db import models
from app.db.errors import InvalidInput, not_found
from app.db.session import unit_of_work
from app.schemas.flights import FareData, FarePatch, FlightData, FlightFilter, FlightUpdate
from app.schemas.reports import FlightSearchParams
from app.services.catalogs import delete_row, get_row, page_rows, update_row
from app.services.reports import rows as report_rows

FLIGHTS = models.Flight.__table__
AIRPORTS = models.Airport.__table__
FARES = models.FlightFare.__table__
TEMPLATES = models.TicketTemplate.__table__
CLASSES = models.ServiceClass.__table__
DISCOUNTS = models.Discount.__table__
FARE_DISCOUNTS = models.FareDiscount.__table__


def page_of_flights(
    engine: Engine, filters: FlightFilter, period: str = "all"
) -> tuple[list[dict], int]:
    """Расписание: маршрут, даты вылета, страница; по времени вылета."""
    departure, arrival = _airports()
    conditions = []
    if filters.departure_iata:
        conditions.append(departure.c.iata_code == filters.departure_iata)
    if filters.arrival_iata:
        conditions.append(arrival.c.iata_code == filters.arrival_iata)
    if filters.date_from:
        conditions.append(FLIGHTS.c.departure_time >= filters.date_from)
    if filters.date_to:
        conditions.append(FLIGHTS.c.departure_time < filters.date_to + timedelta(days=1))
    if period == "upcoming":
        conditions.append(FLIGHTS.c.departure_time > func.now())
    elif period == "past":
        conditions.append(FLIGHTS.c.departure_time <= func.now())
    ordering = (
        (FLIGHTS.c.departure_time.desc(), FLIGHTS.c.flight_id.desc())
        if period == "past"
        else (FLIGHTS.c.departure_time, FLIGHTS.c.flight_id)
    )
    query = _flights(departure, arrival).where(*conditions).order_by(*ordering)
    return page_rows(engine, query, filters.page, filters.limit)


def availability(engine: Engine, flight_ids: list[int]) -> dict[int, str]:
    """Статус продажи для набора рейсов одним запросом."""
    if not flight_ids:
        return {}
    statement = text("""
        SELECT f.flight_id, CASE
            WHEN f.departure_time <= now() THEN 'departed'
            WHEN NOT EXISTS (SELECT 1 FROM flight_fares ff WHERE ff.flight_id = f.flight_id)
                THEN 'no_fares'
            WHEN EXISTS (SELECT 1 FROM flight_fares ff
                         WHERE ff.flight_id = f.flight_id AND ff.available_seats > 0)
             AND EXISTS (SELECT 1 FROM v_flight_seat_map sm
                         WHERE sm.flight_id = f.flight_id AND NOT sm.taken)
                THEN 'available'
            ELSE 'sold_out'
        END AS status
        FROM flights f WHERE f.flight_id IN :ids
    """).bindparams(bindparam("ids", expanding=True))
    with engine.connect() as conn:
        return dict(conn.execute(statement, {"ids": flight_ids}).all())


def search(engine: Engine, params: FlightSearchParams) -> list[dict]:
    """Рейсы на маршрут и дату с тарифами, где хватает мест (запрос flight_search)."""
    return report_rows(engine, "flight_search", params.model_dump())


def on_route(engine: Engine, params: FlightSearchParams) -> tuple[int, int]:
    """Рейсы маршрута за дату вылета: сколько всего и сколько ещё не отправились.
    Так страница поиска отличает «рейсов нет» и «они уже улетели» от «мест не осталось»."""
    departure, arrival = _airports()
    with engine.connect() as conn:
        found = conn.execute(
            select(
                func.count().label("total"),
                func.count().filter(FLIGHTS.c.departure_time > func.now()).label("upcoming"),
            )
            .select_from(
                FLIGHTS.join(departure, departure.c.airport_id == FLIGHTS.c.departure_airport_id)
                .join(arrival, arrival.c.airport_id == FLIGHTS.c.arrival_airport_id)
            )
            .where(
                departure.c.iata_code == params.departure_iata,
                arrival.c.iata_code == params.arrival_iata,
                FLIGHTS.c.departure_time >= params.date,
                FLIGHTS.c.departure_time < params.date + timedelta(days=1),
            )
        ).one()
    return found.total, found.upcoming


def get_flight(engine: Engine, flight_id: int) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(
            _flights(*_airports()).where(FLIGHTS.c.flight_id == flight_id)
        ).one_or_none()
    return dict(row._mapping) if row is not None else None


def create_flight(engine: Engine, data: FlightData) -> dict:
    with unit_of_work(engine) as conn:
        flight_id = conn.execute(insert(FLIGHTS).values(data.model_dump())).inserted_primary_key[0]
        row = conn.execute(
            _flights(*_airports()).where(FLIGHTS.c.flight_id == flight_id)
        ).one()
    return dict(row._mapping)


def update_flight(engine: Engine, flight_id: int, patch: FlightUpdate) -> dict | None:
    """Частичное обновление рейса: связи полей проверяются на цельных данных."""
    changes = patch.model_dump(exclude_unset=True)
    current = get_row(engine, FLIGHTS, flight_id)
    if current is None:
        return None
    if changes:
        merged = {
            name: value
            for name, value in {**current, **changes}.items()
            if name in FlightData.model_fields
        }
        try:
            FlightData.model_validate(merged)
        except ValidationError as error:
            raise InvalidInput(
                [{**item, "loc": ("body", *item["loc"])} for item in error.errors()]
            ) from error
        update_row(engine, FLIGHTS, flight_id, changes)
    return get_flight(engine, flight_id)


def delete_flight(engine: Engine, flight_id: int) -> bool:
    return delete_row(engine, FLIGHTS, flight_id)


def seats(engine: Engine, flight_id: int) -> list[dict]:
    """Карта мест рейса: порядок — по ряду, затем по букве."""
    _require_flight(engine, flight_id)
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT seat_number, taken FROM v_flight_seat_map WHERE flight_id = :id"
                " ORDER BY substring(seat_number FROM '[0-9]+')::int, seat_number"
            ),
            {"id": flight_id},
        ).mappings().all()
    return [dict(row) for row in found]


def fares(engine: Engine, flight_id: int) -> list[dict]:
    """Тарифы рейса: по возрастанию цены."""
    _require_flight(engine, flight_id)
    return _fares_where(engine, FARES.c.flight_id == flight_id)


def get_fare(engine: Engine, fare_id: int) -> dict | None:
    found = _fares_where(engine, FARES.c.flight_fare_id == fare_id)
    return found[0] if found else None


def discounts(engine: Engine, fare_id: int) -> list[dict]:
    """Действующие сейчас скидки, привязанные к тарифу: из них выбирается скидка брони."""
    with engine.connect() as conn:
        found = conn.execute(
            select(
                DISCOUNTS.c.discount_id,
                DISCOUNTS.c.name,
                DISCOUNTS.c.discount_type,
                DISCOUNTS.c.discount_value,
            )
            .join(FARE_DISCOUNTS, FARE_DISCOUNTS.c.discount_id == DISCOUNTS.c.discount_id)
            .where(
                FARE_DISCOUNTS.c.flight_fare_id == fare_id,
                DISCOUNTS.c.start_date <= func.now(),
                DISCOUNTS.c.end_date > func.now(),
            )
            .order_by(DISCOUNTS.c.discount_id)
        ).mappings().all()
    return [dict(row) for row in found]


def create_fare(engine: Engine, flight_id: int, data: FareData) -> dict:
    _require_flight(engine, flight_id)
    with unit_of_work(engine) as conn:
        fare_id = conn.execute(
            insert(FARES).values(flight_id=flight_id, **data.model_dump())
        ).inserted_primary_key[0]
        row = conn.execute(_fares().where(FARES.c.flight_fare_id == fare_id)).one()
    return dict(row._mapping)


def update_fare(engine: Engine, fare_id: int, patch: FarePatch) -> dict | None:
    """Изменение тарифа. Новая цена попадает в историю триггером flight_fares_log_price."""
    found = update_row(engine, FARES, fare_id, patch.model_dump(exclude_unset=True))
    return get_fare(engine, fare_id) if found is not None else None


def delete_fare(engine: Engine, fare_id: int) -> bool:
    return delete_row(engine, FARES, fare_id)


def _require_flight(engine: Engine, flight_id: int) -> None:
    if get_row(engine, FLIGHTS, flight_id) is None:
        raise not_found("Рейс не найден")


def _airports():
    return AIRPORTS.alias("departure"), AIRPORTS.alias("arrival")


def _flights(departure, arrival):
    """Рейсы с кодами ИАТА аэропортов вылета и прилёта."""
    return (
        select(
            FLIGHTS,
            departure.c.iata_code.label("departure_iata"),
            arrival.c.iata_code.label("arrival_iata"),
        )
        .join(departure, departure.c.airport_id == FLIGHTS.c.departure_airport_id)
        .join(arrival, arrival.c.airport_id == FLIGHTS.c.arrival_airport_id)
    )


def _fares():
    """Тарифы с названием шаблона и классом обслуживания."""
    return select(
        FARES,
        TEMPLATES.c.template_name,
        CLASSES.c.name.label("service_class"),
        TEMPLATES.c.refundable,
    ).select_from(
        FARES.join(TEMPLATES, TEMPLATES.c.template_id == FARES.c.template_id).join(
            CLASSES, CLASSES.c.service_class_id == TEMPLATES.c.service_class_id
        )
    )


def _fares_where(engine: Engine, condition) -> list[dict]:
    with engine.connect() as conn:
        found = conn.execute(
            _fares().where(condition).order_by(FARES.c.price, FARES.c.flight_fare_id)
        ).mappings().all()
    return [dict(row) for row in found]
