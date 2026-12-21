"""Гонки двух подключений: кто выигрывает и в каком состоянии остаётся база.

Механику запуска — две транзакции на двух подключениях и ожидание блокировки —
тесты берут из scripts/demo_concurrency.py, то есть ту же, что показывает демонстрация.
"""

from datetime import timedelta

import pytest
from sqlalchemy.exc import DBAPIError

from builders import (
    BASE,
    book,
    booking_summary,
    cancel,
    fare,
    flight,
    passenger_item,
    passengers_for,
    pay,
    payment_row,
    row_count,
    seats_left,
)
from dbkit import sqlstate
from scripts.demo_concurrency import Client, Outcome, named_engine, ordered_race, simultaneous

SALES = ("bookings", "tickets", "payments", "passengers")


@pytest.fixture
def clients(app_settings, db_name):
    """Два клиента прикладной роли на независимых подключениях и наблюдатель её же имени."""
    url = app_settings.model_copy(update={"db_name": db_name}).db_url
    trio = tuple(named_engine(url, f"test-{role}") for role in ("first", "second", "observer"))
    yield trio
    for client in trio:
        client.engine.dispose()


def watch_of(observer: Client):
    """Соединение наблюдателя: каждая проба читает pg_stat_activity в своей транзакции."""
    return observer.engine.connect().execution_options(isolation_level="AUTOCOMMIT")


def winners(outcomes: tuple[Outcome, ...]) -> list[Outcome]:
    """Транзакции, выполненные без отказа базы."""
    return [outcome for outcome in outcomes if outcome.sqlstate is None]


def refusals(outcomes: tuple[Outcome, ...]) -> list[str]:
    return [outcome.sqlstate for outcome in outcomes if outcome.sqlstate]


def race(first, second, watch, action_a, action_b, commit_first: bool = True):
    """Сцена «A заблокировала строку, B ждала»: исходы обеих и событие ожидания B."""
    first_outcome, second_outcome, wait_event = ordered_race(
        first, second, watch, action_a, action_b, commit_first
    )
    return (first_outcome, second_outcome), wait_event


# ===== Одна транзакция =====


def test_failure_on_the_last_step_leaves_no_trace(app_engine, world):
    with app_engine.begin() as conn:
        book(conn, world.fare, passengers_for("12A"))
    with app_engine.connect() as conn:
        before = {table: row_count(conn, table) for table in SALES}

    # Отказ возникает на последнем шаге book_flight — вставке билета на занятое место.
    # До этого транзакция успела списать место, завести бронь, платёж и пассажира.
    with pytest.raises(DBAPIError) as error, app_engine.begin() as conn:
        book(conn, world.refundable_fare, [passenger_item("12A", passport="5555555555")])

    assert sqlstate(error.value) == "23505"
    with app_engine.connect() as conn:
        after = {table: row_count(conn, table) for table in SALES}
        left = seats_left(conn, world.refundable_fare)
    assert after == before
    assert left == 5


# ===== Место в тарифе =====


@pytest.fixture
def last_seat(mig_engine, world) -> int:
    """Тариф с одним свободным местом на отдельном рейсе."""
    with mig_engine.begin() as conn:
        small = flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            departure=BASE + timedelta(days=1),
        )
        return fare(conn, small, world.template, seats=1)


def test_race_for_last_seat_has_exactly_one_winner(clients, mig_engine, last_seat):
    first, second, _ = clients

    outcomes = simultaneous(
        first,
        second,
        lambda conn: book(conn, last_seat, passengers_for("12A")),
        lambda conn: book(conn, last_seat, passengers_for("12B")),
    )

    assert len(winners(outcomes)) == 1
    assert refusals(outcomes) == ["U0001"]
    with mig_engine.connect() as conn:
        assert seats_left(conn, last_seat) == 0
        assert row_count(conn, "tickets") == 1


@pytest.mark.parametrize(
    "first_commits", [True, False], ids=["first-commits", "first-rolls-back"]
)
def test_waiting_transaction_acts_on_the_outcome_of_the_first(
    clients, mig_engine, last_seat, first_commits
):
    first, second, observer = clients
    with watch_of(observer) as watch:
        outcomes, wait_event = race(
            first,
            second,
            watch,
            lambda conn: book(conn, last_seat, passengers_for("12A")),
            lambda conn: book(conn, last_seat, passengers_for("12B")),
            commit_first=first_commits,
        )

    assert wait_event  # вторая транзакция действительно стояла на блокировке
    assert outcomes[0].committed is first_commits
    if first_commits:
        assert refusals(outcomes) == ["U0001"]  # после фиксации A место уже занято
    else:
        assert len(winners(outcomes)) == 2  # откат A вернул место, и его заняла B
    with mig_engine.connect() as conn:
        assert seats_left(conn, last_seat) == 0
        assert row_count(conn, "tickets") == 1


# ===== Место в разных тарифах =====


def test_race_for_one_seat_across_fares_keeps_one_ticket(clients, mig_engine, world):
    first, second, observer = clients
    with watch_of(observer) as watch:
        outcomes, _ = race(
            first,
            second,
            watch,
            lambda conn: book(conn, world.fare, passengers_for("12A")),
            lambda conn: book(conn, world.refundable_fare, passengers_for("12A")),
        )

    assert refusals(outcomes) == ["23505"]
    assert outcomes[1].constraint == "tickets_active_seat_uq"
    with mig_engine.connect() as conn:
        assert seats_left(conn, world.refundable_fare) == 5  # списание откатилось
        assert row_count(conn, "tickets") == 1


def test_reversed_seat_order_never_deadlocks(clients, mig_engine, world):
    with mig_engine.begin() as conn:
        shared = flight(
            conn,
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            departure=BASE + timedelta(days=2),
        )
        first_fare = fare(conn, shared, world.template, seats=50)
        second_fare = fare(conn, shared, world.refundable_template, seats=50)
    first, second, _ = clients

    def attempt(row: int) -> tuple[Outcome, Outcome]:
        seats = (f"{row}A", f"{row}B")
        # У каждой брони свои пассажиры: спор только за места.
        forward = [
            passenger_item(seat, passport=f"{row:04d}1{number:05d}")
            for number, seat in enumerate(seats, 1)
        ]
        backward = [
            passenger_item(seat, passport=f"{row:04d}2{number:05d}")
            for number, seat in enumerate(reversed(seats), 1)
        ]
        return simultaneous(
            first,
            second,
            lambda conn: book(conn, first_fare, forward),
            lambda conn: book(conn, second_fare, backward),
        )

    for row in range(12, 17):
        outcomes = attempt(row)
        assert len(winners(outcomes)) == 1, outcomes
        assert refusals(outcomes) == ["23505"], outcomes  # не 40P01 (взаимоблокировка)
    with mig_engine.connect() as conn:
        assert seats_left(conn, first_fare) + seats_left(conn, second_fare) == 90


# ===== Оплата и отмена одной брони =====


def test_concurrent_payments_take_money_once(clients, mig_engine, world):
    with mig_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
    first, second, _ = clients

    outcomes = simultaneous(
        first, second, lambda conn: pay(conn, code), lambda conn: pay(conn, code)
    )

    assert len(winners(outcomes)) == 1
    assert refusals(outcomes) == ["U0003"]
    with mig_engine.connect() as conn:
        assert payment_row(conn, code)["status"] == "succeeded"
        assert booking_summary(conn, code)["status"] == "paid"


def test_concurrent_cancellations_return_seats_once(clients, mig_engine, world):
    with mig_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A", "12B"))
    first, second, _ = clients

    outcomes = simultaneous(
        first, second, lambda conn: cancel(conn, code), lambda conn: cancel(conn, code)
    )

    assert len(winners(outcomes)) == 1
    assert refusals(outcomes) == ["U0004"]
    with mig_engine.connect() as conn:
        assert seats_left(conn, world.fare) == 10  # 8 + 2, а не 8 + 2 + 2


def test_payment_and_cancellation_run_one_after_another(clients, mig_engine, world):
    with mig_engine.begin() as conn:
        code = book(conn, world.fare, passengers_for("12A"))
    first, second, _ = clients

    outcomes = simultaneous(
        first, second, lambda conn: pay(conn, code), lambda conn: cancel(conn, code)
    )

    assert len(winners(outcomes)) == 1
    with mig_engine.connect() as conn:
        status = booking_summary(conn, code)["status"]
    # Тариф невозвратный: исход зависит от того, кто первым взял блокировку строки брони.
    if status == "paid":
        assert refusals(outcomes) == ["U0005"]
    else:
        assert status == "cancelled"
        assert refusals(outcomes) == ["U0003"]
