"""Наборы данных: воспроизводимость, объёмы, состояния и согласованность с базой."""

from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import Engine, text

from app.seed.generate import TEMPLATES, generate_bench, generate_demo
from app.seed.loader import load_dataset
from builders import (
    book,
    booking_id,
    cancel,
    passenger_item,
    pay,
    payment_row,
    row_count,
    seats_left,
    ticket_statuses,
)

AS_OF = datetime(2030, 6, 14, tzinfo=UTC)  # «сейчас»: результат не зависит от даты прогона
ACTIVE = ("reserved", "issued")


def test_same_seed_gives_same_data():
    assert generate_demo(seed=7, as_of=AS_OF) == generate_demo(seed=7, as_of=AS_OF)


def test_other_seed_gives_other_data():
    assert generate_demo(seed=7, as_of=AS_OF) != generate_demo(seed=8, as_of=AS_OF)


def test_demo_has_every_state_and_boundary_case():
    data = generate_demo(as_of=AS_OF)
    assert data.operational_size >= 1000
    assert {b["status"] for b in data.bookings} == {"pending", "paid", "cancelled"}
    assert {t["status"] for t in data.tickets} == {"reserved", "issued", "cancelled", "refunded"}
    assert {p["status"] for p in data.payments} == {"pending", "succeeded", "cancelled", "refunded"}

    sold_flights = {t["flight_id"] for t in data.tickets}
    past = {f["flight_id"] for f in data.flights if f["departure_time"] <= AS_OF}
    changes = Counter(h["flight_fare_id"] for h in data.price_history)

    assert any(f["available_seats"] == 0 for f in data.flight_fares)  # распроданный тариф
    assert len(sold_flights) < len(data.flights)  # рейс без продаж
    assert sold_flights & past  # билеты на отправившиеся рейсы
    assert any(d["end_date"] <= AS_OF for d in data.discounts)  # истёкшая скидка
    assert any(d["start_date"] > AS_OF for d in data.discounts)  # ещё не начавшаяся
    assert any(t["discount_id"] is not None for t in data.tickets)  # билет со скидкой
    assert len(changes) == len(data.flight_fares) and max(changes.values()) > 1  # цена менялась


def test_generated_rows_obey_business_rules():
    data = generate_demo(as_of=AS_OF)
    fares = {fare["flight_fare_id"]: fare for fare in data.flight_fares}
    capacity = {
        flight["flight_id"]: data.aircraft[flight["aircraft_id"] - 1]["capacity"]
        for flight in data.flights
    }
    refundable = {t["template_id"] for t in data.ticket_templates if t["refundable"]}

    active = [t for t in data.tickets if t["status"] in ACTIVE]
    seats = Counter((t["flight_id"], t["seat_number"]) for t in active)
    assert max(seats.values()) == 1  # одно место — один действующий билет

    taken = Counter(t["flight_fare_id"] for t in active)
    for fare_id, fare in fares.items():
        quota = int(capacity[fare["flight_id"]] * TEMPLATES[fare["template_id"] - 1].share)
        assert fare["available_seats"] + taken[fare_id] == quota  # остаток = квота − проданные

    departures = {f["flight_id"]: f["departure_time"] for f in data.flights}
    totals: dict[int, Decimal] = defaultdict(Decimal)
    for ticket in data.tickets:
        fare = fares[ticket["flight_fare_id"]]
        assert fare["flight_id"] == ticket["flight_id"]  # билет относится к тарифу своего рейса
        if ticket["status"] == "refunded":
            assert fare["template_id"] in refundable  # возврат — только по возвратному тарифу
        totals[ticket["booking_id"]] += ticket["price"] - ticket["discount_amount"]

    departure_of = {t["booking_id"]: departures[t["flight_id"]] for t in data.tickets}
    for booking, payment in zip(data.bookings, data.payments, strict=True):
        assert payment["amount"] == totals[booking["booking_id"]]
        paid_at, refunded_at = payment["paid_at"], payment["refunded_at"]
        limit = departure_of[booking["booking_id"]]
        assert paid_at is None or booking["created_at"] < paid_at < limit
        assert refunded_at is None or paid_at < refunded_at < limit


def test_bench_set_is_large_and_scales():
    full = generate_bench(as_of=AS_OF)
    assert full.operational_size >= 100_000
    assert generate_bench(scale=0.1, as_of=AS_OF).operational_size < full.operational_size


def test_demo_loads_without_rejects_and_business_functions_work_on_it(mig_engine: Engine):
    data = generate_demo(as_of=AS_OF)
    with mig_engine.begin() as conn:
        report = load_dataset(conn, data)
    assert report.rejects == []
    assert report.loaded == data.counts()
    with mig_engine.connect() as conn:
        for table, count in data.counts().items():
            assert row_count(conn, table) == count
        audited = len(data.bookings) + len(data.tickets) + len(data.payments)
        assert row_count(conn, "audit_log") == audited  # триггеры аудита срабатывают и на COPY

    # Загруженные строки согласованы с ожиданиями бизнес-функций: готовую бронь можно
    # оплатить и вернуть, новая бронь получает очередной ключ.
    with mig_engine.begin() as conn:
        pending = conn.execute(
            text("SELECT booking_code FROM bookings WHERE status = 'pending' LIMIT 1")
        ).scalar_one()
        pay(conn, pending)
        assert payment_row(conn, pending)["status"] == "succeeded"

        code, fare_id, seats = conn.execute(
            text(
                "SELECT b.booking_code, ff.flight_fare_id, count(*) AS seats"
                "  FROM bookings b"
                "  JOIN tickets t ON t.booking_id = b.booking_id"
                "  JOIN flight_fares ff ON ff.flight_fare_id = t.flight_fare_id"
                "  JOIN ticket_templates tt ON tt.template_id = ff.template_id"
                " WHERE b.status = 'paid' AND tt.refundable"
                " GROUP BY b.booking_code, ff.flight_fare_id"
                " LIMIT 1"
            )
        ).one()
        cancel(conn, code)
        assert ticket_statuses(conn, code) == ["refunded"] * seats
        assert payment_row(conn, code)["status"] == "refunded"
        assert (
            seats_left(conn, fare_id)
            == data.flight_fares[fare_id - 1]["available_seats"] + seats
        )

        new_fare, flight_id, left = conn.execute(
            text(
                "SELECT ff.flight_fare_id, ff.flight_id, ff.available_seats"
                "  FROM flight_fares ff JOIN flights f USING (flight_id)"
                " WHERE ff.available_seats > 0"
                " ORDER BY ff.flight_fare_id LIMIT 1"
            )
        ).one()
        seat = conn.execute(
            text(
                "SELECT seat_number FROM v_flight_seat_map"
                " WHERE flight_id = :id AND NOT taken LIMIT 1"
            ),
            {"id": flight_id},
        ).scalar_one()
        new_code = book(conn, new_fare, [passenger_item(seat, passport="0000000001")])
        assert seats_left(conn, new_fare) == left - 1
        assert booking_id(conn, new_code) == len(data.bookings) + 1
