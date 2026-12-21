"""Гонки двух подключений: что бывает без блокировок и что даёт book_flight.

    uv run python scripts/demo_concurrency.py

Скрипт создаёт отдельную базу airbooking_concurrency_demo, доводит её миграциями
до актуальной версии, проигрывает три сценария и удаляет базу. База проекта
не затрагивается. Разбор сценариев — в docs/transactions.md.

В каждом сценарии две транзакции работают на независимых подключениях. Чтобы
исход не зависел от того, какой поток первым получит процессор, моменты старта
заданы явно: события и барьеры из threading расставляют транзакции по сцене.
"""

import json
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import URL, Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # запуск файлом, а не модулем

from app.db.bootstrap import drop_database, ensure_database, migrate
from app.settings import MigratorSettings, Settings

DEMO_DATABASE = "airbooking_concurrency_demo"
TIMEOUT = 10.0  # секунд на ожидание потока: больше любой блокировки в сценариях
ACTIVE = "('reserved', 'issued')"

# Как в миграции 0002. Снимается на время сценария 2а и восстанавливается после него.
UNIQUE_SEAT_INDEX = (
    "CREATE UNIQUE INDEX tickets_active_seat_uq ON tickets (flight_id, seat_number)"
    f" WHERE status IN {ACTIVE}"
)


@dataclass(frozen=True)
class Outcome:
    """Итог одной транзакции: результат функции либо отказ базы."""

    value: str | None = None
    sqlstate: str | None = None  # None — транзакция выполнена
    message: str | None = None
    constraint: str | None = None
    committed: bool = True


@dataclass(frozen=True)
class Client:
    """Подключение с именем: по нему транзакцию находят в pg_stat_activity."""

    engine: Engine
    name: str


@dataclass(frozen=True)
class Scene:
    """Что подготовлено в базе: тариф с одним местом и два тарифа одного рейса."""

    last: int
    basic: int
    flexible: int
    flight: int
    passenger: int


@dataclass(frozen=True)
class Report:
    """Исходы сценариев: их проверяют тесты, а человек читает текст сценария."""

    naive_sold: int  # 1а: продано билетов при квоте 1
    last_seat_committed: tuple[Outcome, Outcome]  # 1б
    last_seat_rolled_back: tuple[Outcome, Outcome]  # 1в
    naive_same_seat: int  # 2а: действующих билетов на одном месте
    same_seat: tuple[Outcome, Outcome]  # 2б
    naive_deadlock: tuple[Outcome, Outcome]  # 3а
    ordered_seats: tuple[Outcome, Outcome]  # 3б


# ===== Две транзакции на двух подключениях =====


def named_engine(url: URL, name: str) -> Client:
    engine = create_engine(url, poolclass=NullPool, connect_args={"application_name": name})
    return Client(engine, name)


def transact(
    engine: Engine, action: Callable[[Connection], str], commit: bool = True
) -> Outcome:
    """Выполняет action в транзакции на своём подключении. Отказ базы — тоже исход."""
    try:
        with engine.connect() as conn:
            with conn.begin() as tx:
                value = action(conn)
                if not commit:
                    tx.rollback()
            return Outcome(value=value, committed=commit)
    except DBAPIError as error:
        return Outcome(
            sqlstate=error.orig.sqlstate,
            message=error.orig.diag.message_primary,
            constraint=error.orig.diag.constraint_name,
            committed=False,
        )


def simultaneous(
    first: Client, second: Client, action_a: Callable, action_b: Callable
) -> tuple[Outcome, Outcome]:
    """Две транзакции стартуют вместе; кто первым возьмёт блокировку, решит планировщик."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(transact, first.engine, action_a)
        b = pool.submit(transact, second.engine, action_b)
        return a.result(TIMEOUT), b.result(TIMEOUT)


def ordered_race(
    first: Client,
    second: Client,
    observer: Connection,
    action_first: Callable,
    action_second: Callable,
    commit_first: bool = True,
) -> tuple[Outcome, Outcome, str]:
    """first успевает заблокировать строку; second стартует следом и ждёт исхода first.

    Возвращает исходы обеих транзакций и событие ожидания второй из pg_stat_activity.
    """
    locked, release = threading.Event(), threading.Event()

    def hold(conn: Connection) -> str:
        try:
            value = action_first(conn)
        finally:
            locked.set()  # и при отказе: ожидающая сторона не должна ждать тайм-аута
        release.wait(TIMEOUT)  # транзакция остаётся открытой, пока сцене нужно
        return value

    with ThreadPoolExecutor(max_workers=2) as pool:
        holding = pool.submit(transact, first.engine, hold, commit_first)
        try:
            if not locked.wait(TIMEOUT):
                raise RuntimeError("первая транзакция не дошла до блокировки")
            if holding.done():  # первая завершилась, не удерживая блокировку
                failed = holding.result()
                raise RuntimeError(f"первая транзакция получила отказ: {failed}")
            waiting = pool.submit(transact, second.engine, action_second)
            wait_event = wait_for_lock(observer, second.name)
            release.set()  # исходы можно читать только после сигнала: иначе ждём тайм-аута
            return holding.result(TIMEOUT), waiting.result(TIMEOUT), wait_event
        finally:
            release.set()


def wait_for_lock(observer: Connection, name: str) -> str:
    """Ждёт, пока подключение name не упрётся в блокировку; возвращает событие ожидания.

    Наблюдатель работает от имени той же роли, что и ожидающее подключение:
    подробности чужих сессий в pg_stat_activity видят только привилегированные роли.
    """
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        state = observer.execute(
            text(
                "SELECT wait_event_type, wait_event FROM pg_stat_activity"
                " WHERE application_name = :name"
            ),
            {"name": name},
        ).one_or_none()
        if state is not None and state.wait_event_type == "Lock":
            return state.wait_event
        time.sleep(0.01)
    raise RuntimeError(f"подключение {name} не ждёт блокировку: сцена не воспроизвелась")


# ===== Что делают транзакции =====


def book(conn: Connection, fare: int, seats: Sequence[str]) -> str:
    """Вызов бизнес-функции так, как его делает приложение."""
    items = [
        {
            "seat": seat,
            "first_name": "Анна",
            "last_name": "Петрова",
            "passport_number": f"{fare * 100 + number:010d}",
        }
        for number, seat in enumerate(seats, start=1)
    ]
    return conn.execute(
        text("SELECT book_flight(:fare, CAST(:items AS jsonb), NULL)"),
        {"fare": fare, "items": json.dumps(items, ensure_ascii=False)},
    ).scalar_one()


_codes = iter(range(1, 1_000_000))


def open_booking(conn: Connection) -> int:
    """Бронь в статусе pending с платежом. Возвращает booking_id."""
    booking = conn.execute(
        text(
            "INSERT INTO bookings (booking_code, status) VALUES (:code, 'pending')"
            " RETURNING booking_id"
        ),
        {"code": f"{next(_codes):06d}"},
    ).scalar_one()
    conn.execute(
        text("INSERT INTO payments (booking_id, amount, status) VALUES (:booking, 0, 'pending')"),
        {"booking": booking},
    )
    return booking


def insert_ticket(conn: Connection, scene: Scene, fare: int, booking: int, seat: str) -> None:
    conn.execute(
        text(
            "INSERT INTO tickets (booking_id, passenger_id, flight_id, flight_fare_id,"
            " seat_number, price, status)"
            " SELECT :booking, :passenger, flight_id, flight_fare_id, :seat, price, 'reserved'"
            " FROM flight_fares WHERE flight_fare_id = :fare"
        ),
        {"booking": booking, "passenger": scene.passenger, "seat": seat, "fare": fare},
    )


def sell_directly(conn: Connection, scene: Scene, fare: int, seat: str) -> None:
    """Те же строки, что пишет book_flight, но без её проверок и блокировок."""
    booking = open_booking(conn)
    insert_ticket(conn, scene, fare, booking, seat)


def naive_sell(gate: threading.Barrier, scene: Scene, fare: int, seat: str) -> Callable:
    """Прочитать остаток, решить, записать вычисленное в приложении значение."""

    def action(conn: Connection) -> str:
        left = conn.execute(
            text("SELECT available_seats FROM flight_fares WHERE flight_fare_id = :fare"),
            {"fare": fare},
        ).scalar_one()
        gate.wait(TIMEOUT)  # обе транзакции прочитали остаток раньше, чем кто-либо записал
        if left < 1:
            return "отказ: свободных мест нет"
        sell_directly(conn, scene, fare, seat)
        conn.execute(
            text("UPDATE flight_fares SET available_seats = :left WHERE flight_fare_id = :fare"),
            {"left": left - 1, "fare": fare},
        )
        return f"билет продан; остаток прочитан {left}, записан {left - 1}"

    return action


def naive_take_seat(gate: threading.Barrier, scene: Scene, fare: int, seat: str) -> Callable:
    """Узнать занятость места чтением, затем вставить билет."""

    def action(conn: Connection) -> str:
        taken = conn.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM tickets WHERE flight_id = :flight"
                f" AND seat_number = :seat AND status IN {ACTIVE})"
            ),
            {"flight": scene.flight, "seat": seat},
        ).scalar_one()
        gate.wait(TIMEOUT)  # обе транзакции узнали, что место свободно
        if taken:
            return "отказ: место занято"
        sell_directly(conn, scene, fare, seat)
        return f"билет на место {seat} продан"

    return action


def naive_in_request_order(
    mine: threading.Event, other: threading.Event, scene: Scene, fare: int, seats: tuple[str, str]
) -> Callable:
    """Места вставляются в порядке запроса; после первой вставки ход переходит к другой."""

    def action(conn: Connection) -> str:
        booking = open_booking(conn)
        insert_ticket(conn, scene, fare, booking, seats[0])
        mine.set()
        other.wait(TIMEOUT)
        insert_ticket(conn, scene, fare, booking, seats[1])
        return f"билеты на места {', '.join(seats)} проданы"

    return action


# ===== Подготовка сцены и чтение состояния =====


def prepare(owner: Engine) -> Scene:
    """Минимальный мир для сцен: два рейса, три тарифа, пассажир для прямых вставок."""
    with owner.begin() as conn:
        departure_airport, arrival_airport = conn.execute(
            text(
                "INSERT INTO airports (name, city, iata_code) VALUES"
                " ('Шереметьево', 'Москва', 'SVO'), ('Пулково', 'Санкт-Петербург', 'LED')"
                " RETURNING airport_id"
            )
        ).scalars()
        aircraft = conn.execute(
            text(
                "INSERT INTO aircraft (model, registration_number, capacity)"
                " VALUES ('Airbus A320', 'VP-DEMO', 180) RETURNING aircraft_id"
            )
        ).scalar_one()
        economy = conn.execute(
            text(
                "INSERT INTO service_classes (name, description)"
                " VALUES ('Эконом', 'Стандартное обслуживание') RETURNING service_class_id"
            )
        ).scalar_one()
        basic, flexible = conn.execute(
            text(
                "INSERT INTO ticket_templates (service_class_id, template_name, baggage_kg,"
                " refundable, changeable) VALUES"
                " (:class, 'Эконом Базовый', 10, false, false),"
                " (:class, 'Эконом Гибкий', 20, true, true) RETURNING template_id"
            ),
            {"class": economy},
        ).scalars()
        passenger = conn.execute(
            text(
                "INSERT INTO passengers (first_name, last_name, passport_number)"
                " VALUES ('Иван', 'Иванов', '9000000001') RETURNING passenger_id"
            )
        ).scalar_one()

        flights = []
        for day in (1, 2):
            departure = datetime(2030, 6, day, 8, tzinfo=UTC)
            flights.append(
                conn.execute(
                    text(
                        "INSERT INTO flights (flight_number, departure_airport_id,"
                        " arrival_airport_id, aircraft_id, departure_time, arrival_time)"
                        " VALUES (:number, :from, :to, :aircraft, :departure, :arrival)"
                        " RETURNING flight_id"
                    ),
                    {
                        "number": f"SU{1000 + day}",
                        "from": departure_airport,
                        "to": arrival_airport,
                        "aircraft": aircraft,
                        "departure": departure,
                        "arrival": departure + timedelta(hours=2),
                    },
                ).scalar_one()
            )

        # last — тариф с одним местом (сценарий 1); basic и flexible — два тарифа
        # одного рейса (сценарии 2 и 3).
        last, basic_fare, flexible_fare = conn.execute(
            text(
                "INSERT INTO flight_fares (flight_id, template_id, price, available_seats) VALUES"
                " (:last, :basic, 5000, 1), (:shared, :basic, 5000, 10),"
                " (:shared, :flexible, 12000, 5) RETURNING flight_fare_id"
            ),
            {"last": flights[0], "shared": flights[1], "basic": basic, "flexible": flexible},
        ).scalars()
    return Scene(last, basic_fare, flexible_fare, flight=flights[1], passenger=passenger)


def fare_state(engine: Engine, fare: int) -> tuple[int, int]:
    """Действующие билеты тарифа и остаток мест в нём."""
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT (SELECT count(*) FROM tickets WHERE flight_fare_id = :fare"
                f" AND status IN {ACTIVE}),"
                " (SELECT available_seats FROM flight_fares WHERE flight_fare_id = :fare)"
            ),
            {"fare": fare},
        ).one()


def active_on_seat(engine: Engine, flight: int, seat: str) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT count(*) FROM tickets WHERE flight_id = :flight"
                f" AND seat_number = :seat AND status IN {ACTIVE}"
            ),
            {"flight": flight, "seat": seat},
        ).scalar_one()


def forget_direct_rows(engine: Engine, scene: Scene) -> None:
    """Убирает строки небезопасных сценариев: следующей сцене нужна чистая база.

    book_flight не пользуется пассажиром scene.passenger, поэтому его билеты —
    только результат прямых вставок.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM payments WHERE booking_id IN"
                " (SELECT booking_id FROM tickets WHERE passenger_id = :passenger)"
            ),
            {"passenger": scene.passenger},
        )
        conn.execute(
            text("DELETE FROM tickets WHERE passenger_id = :passenger"),
            {"passenger": scene.passenger},
        )
        conn.execute(
            text(
                "DELETE FROM bookings WHERE status = 'pending'"
                " AND booking_id NOT IN (SELECT booking_id FROM tickets)"
            )
        )


# ===== Сценарии =====


def refusal(outcome: Outcome) -> str:
    """Отказ базы одной строкой: код, ограничение, сообщение."""
    place = f" ({outcome.constraint})" if outcome.constraint else ""
    return f"отказ {outcome.sqlstate}{place} — {outcome.message}"


def show_race(
    app: tuple[Client, Client],
    watch: Connection,
    out: Callable[[str], None],
    action_first: Callable,
    action_second: Callable,
    commit_first: bool = True,
) -> tuple[tuple[Outcome, Outcome], str]:
    """Сцена «A заблокировала строку, B ждёт»: проигрывает и печатает по шагам."""
    first, second, wait_event = ordered_race(
        app[0], app[1], watch, action_first, action_second, commit_first
    )
    outcomes = (first, second)
    first_line = f"бронь {first.value} создана" if first.value else refusal(first)
    second_line = f"бронь {second.value} создана" if second.value else refusal(second)
    out(f"    A: {first_line}; транзакция ещё открыта")
    out(f"    B: ожидает (pg_stat_activity: wait_event_type Lock, wait_event {wait_event})")
    out(f"    A: {'COMMIT' if commit_first else 'ROLLBACK'}")
    out(f"    B после ожидания: {second_line}")
    return outcomes, wait_event


def scenarios(
    owner: Engine,
    naive: tuple[Client, Client],
    app: tuple[Client, Client],
    watch: Connection,
    scene: Scene,
    out: Callable[[str], None],
) -> Report:
    out("")
    out("Сценарий 1. Последнее место тарифа: два покупателя, свободно 1 место")
    out("  1а. Без блокировок: прочитать остаток и записать «остаток − 1»")
    gate = threading.Barrier(2)
    naive_outcomes = simultaneous(
        *naive,
        naive_sell(gate, scene, scene.last, "12A"),
        naive_sell(gate, scene, scene.last, "12B"),
    )
    for label, outcome in zip(("A", "B"), naive_outcomes, strict=True):
        out(f"    {label}: {outcome.value}")
    naive_sold, left = fare_state(owner, scene.last)
    out(
        f"    Итог: продано билетов {naive_sold} при квоте 1, остаток {left}."
        " Ни одна транзакция не получила ошибку: перепродажа."
    )
    forget_direct_rows(owner, scene)
    with owner.begin() as conn:
        conn.execute(
            text("UPDATE flight_fares SET available_seats = 1 WHERE flight_fare_id = :fare"),
            {"fare": scene.last},
        )
    out("    Тариф возвращён в исходное состояние: снова 1 место.")

    out("  1б. book_flight: UPDATE … WHERE available_seats >= n — одна команда")
    committed, _ = show_race(
        app,
        watch,
        out,
        lambda conn: book(conn, scene.last, ["12A"]),
        lambda conn: book(conn, scene.last, ["12B"]),
    )
    sold, left = fare_state(owner, scene.last)
    out(f"    Итог: продано билетов {sold}, остаток {left}.")

    out("  1в. То же снова, но A откатывается вместо фиксации")
    with app[0].engine.begin() as conn:
        conn.execute(text("SELECT cancel_booking(:code)"), {"code": committed[0].value})
    out("    Бронь из 1б отменена: место вернулось в тариф.")
    rolled_back, _ = show_race(
        app,
        watch,
        out,
        lambda conn: book(conn, scene.last, ["12C"]),
        lambda conn: book(conn, scene.last, ["12D"]),
        commit_first=False,
    )
    sold, left = fare_state(owner, scene.last)
    out(f"    Итог: продано билетов {sold}, остаток {left}.")

    out("")
    out("Сценарий 2. Одно место в разных тарифах: оба покупают 12A")
    out("  2а. Без уникального индекса: узнать занятость места чтением и вставить билет")
    with owner.begin() as conn:
        conn.execute(text("DROP INDEX tickets_active_seat_uq"))
    gate = threading.Barrier(2)
    naive_outcomes = simultaneous(
        *naive,
        naive_take_seat(gate, scene, scene.basic, "12A"),
        naive_take_seat(gate, scene, scene.flexible, "12A"),
    )
    for label, outcome in zip(("A", "B"), naive_outcomes, strict=True):
        out(f"    {label}: {outcome.value}")
    naive_same_seat = active_on_seat(owner, scene.flight, "12A")
    out(
        f"    Итог: действующих билетов на месте 12A — {naive_same_seat}."
        " Обоим чтение сказало «свободно», ошибок нет."
    )
    forget_direct_rows(owner, scene)
    with owner.begin() as conn:
        conn.execute(text(UNIQUE_SEAT_INDEX))
    out("    Уникальный индекс восстановлен.")

    out("  2б. book_flight: B ждёт исхода A и после её фиксации получает отказ")
    same_seat, _ = show_race(
        app,
        watch,
        out,
        lambda conn: book(conn, scene.basic, ["12B"]),
        lambda conn: book(conn, scene.flexible, ["12B"]),
    )
    _, flexible_left = fare_state(owner, scene.flexible)
    out(
        f"    Остаток тарифа B: {flexible_left} из 5."
        " Списание мест откатилось вместе с транзакцией B."
    )

    out("")
    out("Сценарий 3. Порядок вставки: A бронирует 12A и 13A, B — 13A и 12A")
    out("  3а. Без сортировки: места вставляются в порядке запроса")
    a_went, b_went = threading.Event(), threading.Event()
    deadlock = simultaneous(
        *naive,
        naive_in_request_order(a_went, b_went, scene, scene.basic, ("12A", "13A")),
        naive_in_request_order(b_went, a_went, scene, scene.flexible, ("13A", "12A")),
    )
    for label, outcome in zip(("A", "B"), deadlock, strict=True):
        out(f"    {label}: {outcome.value or refusal(outcome)}")
    if any(outcome.sqlstate == "40P01" for outcome in deadlock):
        out("    Итог: каждая держит одно место и ждёт второе — взаимоблокировка.")
        out("    СУБД обнаружила цикл, прервала одну транзакцию (40P01), вторая завершилась.")
    else:
        out("    Итог: взаимоблокировка не возникла.")
    forget_direct_rows(owner, scene)

    out("  3б. book_flight сортирует места: обе начинают с 12A, вторая ждёт и получает отказ")
    ordered_seats, _ = show_race(
        app,
        watch,
        out,
        lambda conn: book(conn, scene.basic, ["12A", "13A"]),
        lambda conn: book(conn, scene.flexible, ["13A", "12A"]),
    )
    return Report(
        naive_sold=naive_sold,
        last_seat_committed=committed,
        last_seat_rolled_back=rolled_back,
        naive_same_seat=naive_same_seat,
        same_seat=same_seat,
        naive_deadlock=deadlock,
        ordered_seats=ordered_seats,
    )


def run(owner: Engine, app_url: URL, out: Callable[[str], None]) -> Report:
    """Проигрывает сценарии в пустой базе. app_url — подключение прикладной роли к ней."""
    scene = prepare(owner)
    naive = named_engine(owner.url, "naive-A"), named_engine(owner.url, "naive-B")
    app = named_engine(app_url, "app-A"), named_engine(app_url, "app-B")
    observer = named_engine(app_url, "observer")
    try:
        with observer.engine.connect() as connection:
            watch = connection.execution_options(isolation_level="AUTOCOMMIT")
            version, isolation = watch.execute(
                text(
                    "SELECT current_setting('server_version'),"
                    " current_setting('default_transaction_isolation')"
                )
            ).one()
            out(f"PostgreSQL {version}; изоляция по умолчанию: {isolation}")
            out("Небезопасные варианты пишут в таблицы от роли владельца схемы — так")
            out("выглядело бы приложение без бизнес-функций. Рабочие варианты вызывает")
            out("прикладная роль через book_flight.")
            return scenarios(owner, naive, app, watch, scene, out)
    finally:
        for client in (*naive, *app, observer):
            client.engine.dispose()


def main() -> int:
    migrator = MigratorSettings()
    admin_url = migrator.db_url.set(database="postgres")
    drop_database(admin_url, DEMO_DATABASE)  # могла остаться от прерванного запуска
    ensure_database(migrator.db_url, DEMO_DATABASE)
    url = migrator.db_url.set(database=DEMO_DATABASE)
    migrate(url)
    print(f"База {DEMO_DATABASE} создана заново и доведена миграциями до head.")
    owner = create_engine(url, poolclass=NullPool)
    try:
        run(owner, Settings().db_url.set(database=DEMO_DATABASE), print)
    finally:
        owner.dispose()
        drop_database(admin_url, DEMO_DATABASE)
    print(f"\nБаза {DEMO_DATABASE} удалена.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
