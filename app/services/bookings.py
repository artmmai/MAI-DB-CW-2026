"""Бронирование, оплата, отмена и список броней.

Каждая операция — одна транзакция с вызовом бизнес-функции базы. Результат читается
в той же транзакции, чтобы клиент увидел уже зафиксированное состояние.
"""

import json

from sqlalchemy import Connection, Engine, column, func, select, table, text
from sqlalchemy.engine import RowMapping

from app.db.errors import not_found
from app.db.models import Booking
from app.db.session import unit_of_work
from app.schemas.bookings import (
    AuditEntry,
    BookingCreate,
    BookingFilter,
    BookingOut,
    BookingSummary,
    PassengerOut,
    PaymentOut,
    TicketOut,
)
from app.services.catalogs import page_rows

BOOK = text("SELECT book_flight(:fare, CAST(:items AS jsonb), :discount)")
PAY = text("SELECT pay_booking(:code, :method, :ref)")
CANCEL = text("SELECT cancel_booking(:code)")

DETAIL = text(
    """
    SELECT b.booking_code, b.status, b.created_at,
           t.ticket_id, t.seat_number, t.price, t.discount_amount,
           t.status AS ticket_status,
           p.first_name, p.last_name, p.passport_number,
           pay.amount, pay.method, pay.status AS payment_status,
           pay.paid_at, pay.refunded_at, pay.external_ref
      FROM bookings b
      LEFT JOIN tickets t ON t.booking_id = b.booking_id
      LEFT JOIN passengers p ON p.passenger_id = t.passenger_id
      LEFT JOIN payments pay ON pay.booking_id = b.booking_id
     WHERE b.booking_code = :code
     ORDER BY t.ticket_id
    """
)

# Представление v_booking_summary без модели SQLAlchemy: колонки перечислены,
# потому что по ним строятся фильтры и сортировка.
SUMMARY = table(
    "v_booking_summary",
    column("booking_id"),
    column("booking_code"),
    column("created_at"),
    column("status"),
    column("ticket_count"),
    column("issued_count"),
    column("total_amount"),
    column("flight_numbers"),
    column("payment_status"),
    column("payment_method"),
    column("paid_at"),
    column("refunded_at"),
)

BOOKING_EXISTS = text("SELECT 1 FROM bookings WHERE booking_code = :code")

# Строки журнала о брони, её платеже и её билетах. Каждой строке в журнале
# соответствует пара «таблица, ключ» — по ней записи и отбираются.
HISTORY = text(
    """
    SELECT a.changed_at, a.table_name, a.operation, a.row_pk, a.changed_data
      FROM audit_log a
      JOIN (
          SELECT 'bookings' AS table_name, b.booking_id AS row_pk
            FROM bookings b
           WHERE b.booking_code = :code
          UNION ALL
          SELECT 'payments', p.payment_id
            FROM payments p
            JOIN bookings b ON b.booking_id = p.booking_id
           WHERE b.booking_code = :code
          UNION ALL
          SELECT 'tickets', t.ticket_id
            FROM tickets t
            JOIN bookings b ON b.booking_id = t.booking_id
           WHERE b.booking_code = :code
      ) subject USING (table_name, row_pk)
     ORDER BY a.changed_at, a.audit_id
    """
)


def book(engine: Engine, request: BookingCreate) -> BookingOut:
    items = [passenger.model_dump() for passenger in request.passengers]
    with unit_of_work(engine) as conn:
        code = conn.execute(
            BOOK,
            {
                "fare": request.flight_fare_id,
                "items": json.dumps(items, ensure_ascii=False),
                "discount": request.discount_id,
            },
        ).scalar_one()
        return _read(conn, code)


def pay(engine: Engine, code: str, method: str, external_ref: str | None) -> BookingOut:
    with unit_of_work(engine) as conn:
        conn.execute(PAY, {"code": code, "method": method, "ref": external_ref})
        return _read(conn, code)


def cancel(engine: Engine, code: str) -> BookingOut:
    with unit_of_work(engine) as conn:
        conn.execute(CANCEL, {"code": code})
        return _read(conn, code)


def get(engine: Engine, code: str) -> BookingOut:
    with engine.connect() as conn:
        found = _read(conn, code)
    if found is None:
        raise not_found("Бронь с таким кодом не найдена")
    return found


def history(engine: Engine, code: str) -> list[AuditEntry]:
    """История изменений брони по журналу аудита: она сама, её билеты и платёж."""
    with engine.connect() as conn:
        if conn.execute(BOOKING_EXISTS, {"code": code}).first() is None:
            raise not_found("Бронь с таким кодом не найдена")
        rows = conn.execute(HISTORY, {"code": code}).mappings().all()
    return [AuditEntry.model_validate(row) for row in rows]


OWN_SORTS = ("created_at", "status", "booking_code")  # сортировка по столбцам самой брони


def find(engine: Engine, filters: BookingFilter) -> tuple[list[BookingSummary], int]:
    """Список броней: фильтр, сортировка по разрешённому полю, страница."""
    if filters.sort in OWN_SORTS and filters.payment_status is None:
        return _page_of_keys(engine, filters)
    return _whole_summary(engine, filters)


def _own_conditions(filters: BookingFilter, columns) -> list:
    """Фильтры по столбцам самой брони: годятся и таблице, и представлению."""
    conditions = []
    if filters.status:
        conditions.append(columns.status == filters.status)
    if filters.created_from:
        conditions.append(columns.created_at >= filters.created_from)
    if filters.created_to:
        conditions.append(columns.created_at < filters.created_to)
    return conditions


def _page_of_keys(engine: Engine, filters: BookingFilter) -> tuple[list[BookingSummary], int]:
    """Страница в два шага: ключи из bookings, затем подробности только для них.

    Представление считает билеты и платёж каждой брони — для списка «сначала новые»
    это работа по всем броням ради двадцати строк. Ключи же отбираются и сортируются
    в самой таблице, где порядок задаёт индекс по created_at.
    """
    bookings = Booking.__table__
    conditions = _own_conditions(filters, bookings.c)
    ordered = getattr(bookings.c[filters.sort], filters.order)()
    keys = (
        select(bookings.c.booking_id)
        .where(*conditions)
        .order_by(ordered, bookings.c.booking_id)
        .offset((filters.page - 1) * filters.limit)
        .limit(filters.limit)
    )
    with engine.connect() as conn:
        total = conn.execute(
            select(func.count()).select_from(bookings).where(*conditions)
        ).scalar_one()
        ids = conn.execute(keys).scalars().all()
        if not ids:
            return [], total
        summary = (
            select(SUMMARY)
            .where(SUMMARY.c.booking_id.in_(ids))
            .order_by(getattr(SUMMARY.c[filters.sort], filters.order)(), SUMMARY.c.booking_id)
        )
        page = conn.execute(summary).mappings().all()
    return [BookingSummary.model_validate(row) for row in page], total


def _whole_summary(engine: Engine, filters: BookingFilter) -> tuple[list[BookingSummary], int]:
    """Список по представлению целиком: фильтр по оплате и сортировка по сумме брони
    считаются из билетов и платежей — раньше конца представления их не узнать."""
    conditions = _own_conditions(filters, SUMMARY.c)
    if filters.payment_status:
        conditions.append(SUMMARY.c.payment_status == filters.payment_status)
    ordered = getattr(SUMMARY.c[filters.sort], filters.order)()
    query = select(SUMMARY).where(*conditions).order_by(ordered, SUMMARY.c.booking_id)
    page, total = page_rows(engine, query, filters.page, filters.limit)
    return [BookingSummary.model_validate(row) for row in page], total


def _read(conn: Connection, code: str) -> BookingOut | None:
    """Бронь с пассажирами и платежом; None, если кода нет."""
    rows = conn.execute(DETAIL, {"code": code}).mappings().all()
    if not rows:
        return None
    head = rows[0]
    return BookingOut(
        booking_code=head["booking_code"],
        status=head["status"],
        created_at=head["created_at"],
        tickets=[_ticket(row) for row in rows],
        payment=PaymentOut(
            amount=head["amount"],
            method=head["method"],
            status=head["payment_status"],
            paid_at=head["paid_at"],
            refunded_at=head["refunded_at"],
            external_ref=head["external_ref"],
        ),
    )


def _ticket(row: RowMapping) -> TicketOut:
    return TicketOut(
        ticket_id=row["ticket_id"],
        seat_number=row["seat_number"],
        price=row["price"],
        discount_amount=row["discount_amount"],
        status=row["ticket_status"],
        passenger=PassengerOut(
            first_name=row["first_name"],
            last_name=row["last_name"],
            passport_number=row["passport_number"],
        ),
    )
