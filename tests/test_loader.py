"""Пакетный загрузчик: что он пропускает, что отвергает и о чём сообщает."""

import csv
import json
from pathlib import Path

from sqlalchemy import Engine, text

from app.seed.loader import (
    LoadReport,
    Reject,
    load_table,
    read_csv,
    sync_sequences,
    write_rejects,
)
from builders import World, booking, passenger

TICKET_COLUMNS = (
    "ticket_id,booking_id,passenger_id,flight_id,flight_fare_id,"
    "seat_number,price,discount_id,discount_amount,status"
)


def airport_row(airport_id, iata_code: str, name: str = "Аэропорт") -> dict:
    return {"airport_id": airport_id, "name": name, "city": "Город", "iata_code": iata_code}


def test_rows_with_broken_fields_never_reach_the_database(mig_engine: Engine):
    rows = [
        airport_row(1, "SVO"),
        airport_row(2, ""),  # пустой обязательный код
        {"airport_id": 3, "name": "Пулково", "city": "Санкт-Петербург"},  # нет iata_code
        airport_row(4, "KZN") | {"country": "RU"},  # лишнее поле
        airport_row("пять", "VVO"),  # ключ — не число
    ]
    with mig_engine.begin() as conn:
        loaded, rejects = load_table(conn, "airports", rows)
        stored = conn.execute(text("SELECT airport_id FROM airports")).scalars().all()
    assert loaded == 1
    assert stored == [1]
    assert [(reject.row, reject.reason.split(":")[0]) for reject in rejects] == [
        (2, "iata_code"),
        (3, "iata_code"),
        (4, "country"),
        (5, "airport_id"),
    ]


def test_rows_the_database_rejects_are_named_and_the_rest_are_loaded(mig_engine: Engine):
    rows = [
        airport_row(1, "SVO", "Шереметьево"),
        airport_row(2, "moscow"),  # формат кода
        airport_row(3, "LED", "Пулково"),
        airport_row(4, "LED", "Пулково-2"),  # повтор кода
        airport_row(5, "KZN", "К" * 121),  # длина имени
    ]
    with mig_engine.begin() as conn:
        loaded, rejects = load_table(conn, "airports", rows)
        # После отказов соединение работает: отказы откатаны точечно, не целиком.
        stored = conn.execute(text("SELECT airport_id FROM airports ORDER BY 1")).scalars().all()
    assert loaded == 2
    assert stored == [1, 3]
    assert [(reject.row, reject.data["iata_code"]) for reject in rejects] == [
        (2, "moscow"),
        (4, "LED"),
        (5, "KZN"),
    ]
    assert "airports_iata_code_format_ck" in rejects[0].reason
    assert "airports_iata_code_uq" in rejects[1].reason
    assert "airports_name_len_ck" in rejects[2].reason


def test_row_pointing_to_a_missing_parent_is_rejected(mig_engine: Engine, world: World):
    # Скидка в world привязана только к первому тарифу: вторая строка ссылается на тариф,
    # которого нет, а первая для world.refundable_fare новая.
    rows = [
        {"flight_fare_id": world.refundable_fare, "discount_id": world.discount},
        {"flight_fare_id": world.fare + 500, "discount_id": world.discount},
    ]
    with mig_engine.begin() as conn:
        loaded, rejects = load_table(conn, "fare_discounts", rows)
    assert (loaded, [reject.row for reject in rejects]) == (1, [2])
    assert "fare_discounts_flight_fare_id_fk" in rejects[0].reason


def test_csv_file_loads_and_empty_optional_field_becomes_null(
    scratch_dir: Path, mig_engine: Engine, world: World
):
    with mig_engine.begin() as conn:
        booking_id = booking(conn)
        passenger_id = passenger(conn)
        source = scratch_dir / "tickets.csv"
        source.write_text(
            "\n".join(
                [
                    TICKET_COLUMNS,
                    f"500,{booking_id},{passenger_id},{world.flight},{world.fare},12A,5000,,0,reserved",
                    f"501,{booking_id},{passenger_id},{world.flight},{world.fare},12B,5000,{world.discount},500,issued",
                    f"502,{booking_id},{passenger_id},{world.flight},{world.fare},12C,abc,,0,issued",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        loaded, rejects = load_table(conn, "tickets", read_csv(source))
        sync_sequences(conn)

        # Явные ключи не ломают нумерацию: следующий билет идёт сразу за последним
        # загруженным (501).
        next_id = conn.execute(
            text(
                "INSERT INTO tickets (booking_id, passenger_id, flight_id, flight_fare_id,"
                " seat_number, price, status)"
                " VALUES (:booking, :passenger, :flight, :fare, '12D', 100, 'reserved')"
                " RETURNING ticket_id"
            ),
            {
                "booking": booking_id,
                "passenger": passenger_id,
                "flight": world.flight,
                "fare": world.fare,
            },
        ).scalar_one()
        no_discount = conn.execute(
            text("SELECT discount_id IS NULL FROM tickets WHERE ticket_id = 500")
        ).scalar_one()

    assert loaded == 2
    assert [(reject.row, reject.reason.split(":")[0]) for reject in rejects] == [(3, "price")]
    assert next_id == 502
    assert no_discount


def test_rejects_file_explains_every_rejected_row(scratch_dir: Path):
    reason = "повтор кода (airports_iata_code_uq)"
    report = LoadReport(
        {"airports": 1}, [Reject("airports", 4, reason, airport_row(4, "LED"))]
    )
    target = scratch_dir / "rejects.csv"
    write_rejects(report, target)
    with target.open(encoding="utf-8", newline="") as source:
        header, *rows = list(csv.reader(source))
    assert header == ["table", "row", "reason", "data"]
    assert rows[0][:3] == ["airports", "4", reason]
    assert json.loads(rows[0][3]) == airport_row(4, "LED")
