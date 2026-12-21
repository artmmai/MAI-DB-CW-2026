"""Контрольные данные отчётов: небольшая рукописная схема продаж.

Числа подобраны так, чтобы результат каждого отчёта можно было посчитать на бумаге.
Ожидаемые значения — в tests/test_reports.py; здесь только сами данные.

Расклад (цены — по тарифу, выручка — по оплаченным билетам):

| Бронь | Рейс, тариф                | Мест | Исход              | Выручка |
|-------|----------------------------|------|--------------------|---------|
| K1    | F1, базовый, скидка 10 %   | 2    | оплачена           | 9000    |
| K2    | F1, гибкий                 | 1    | оплачена           | 12000   |
| K3    | F1, базовый                | 1    | ждёт оплаты        | 0       |
| K4    | F1, гибкий                 | 1    | оплачена, возврат  | 0       |
| K5    | F2, базовый                | 3    | оплачена           | 15000   |
| K6    | F2, гибкий                 | 1    | ждёт оплаты        | 0       |
| K7    | F3, базовый                | 1    | оплачена           | 6000    |
| K8    | F3, бизнес                 | 1    | оплачена           | 25000   |
| K9    | F4, базовый (всего 2 мест) | 2    | оплачена           | 16000   |
| K10   | F5, базовый                | 2    | оплачена           | 12000   |

Рейсы: F1 SVO→LED 1 июня, F2 SVO→LED 2 июня, F3 LED→SVO 3 июня,
F4 SVO→AER 15 июня, F5 LED→SVO 5 июля — всё 2030 года.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Engine

from builders import (
    World,
    airport,
    book,
    build_world,
    cancel,
    discount,
    fare,
    flight,
    link_discount,
    passenger_item,
    pay,
    service_class,
    template,
)

JUNE = datetime(2030, 6, 1, tzinfo=UTC)


@dataclass
class Ledger:
    world: World  # F1 с тарифами world.fare (базовый, 5000) и world.refundable_fare (гибкий, 12000)
    f2: int
    f3: int
    f4: int
    f5: int
    f2_basic: int
    f3_business: int
    f5_basic: int
    seasonal: int  # скидка 5 %: действует, привязана к F2, ни разу не применена
    codes: dict[str, str]  # K1…K10 → код брони


def build_ledger(owner: Engine, app: Engine) -> Ledger:
    """Строит схему: справочники — от владельца, бронирование — бизнес-функциями."""
    world = build_world(owner)
    with owner.begin() as conn:
        sochi = airport(conn, "AER", city="Сочи")
        business = service_class(conn, "Бизнес")
        club = template(
            conn, business, name="Бизнес", baggage_kg=30, refundable=True, changeable=True
        )
        f2 = flight(
            conn, world.aircraft, world.departure_airport, world.arrival_airport,
            departure=JUNE + timedelta(days=1),
        )
        f3 = flight(
            conn, world.aircraft, world.arrival_airport, world.departure_airport,
            departure=JUNE + timedelta(days=2),
        )
        f4 = flight(
            conn,
            world.aircraft,
            world.departure_airport,
            sochi,
            departure=JUNE + timedelta(days=14, hours=2),
        )
        f5 = flight(
            conn,
            world.aircraft,
            world.arrival_airport,
            world.departure_airport,
            departure=JUNE + timedelta(days=34),
        )
        f2_basic = fare(conn, f2, world.template, price=5000, seats=10)
        f2_flex = fare(conn, f2, world.refundable_template, price=12000, seats=5)
        f3_business = fare(conn, f3, club, price=25000, seats=4)
        f3_basic = fare(conn, f3, world.template, price=6000, seats=10)
        f4_basic = fare(conn, f4, world.template, price=8000, seats=2)
        f5_basic = fare(conn, f5, world.template, price=6000, seats=20)
        seasonal = discount(conn, "Сезонная", value=Decimal("5"))
        expired = discount(
            conn,
            "Истёкшая",
            start=datetime.now(UTC) - timedelta(days=2),
            end=datetime.now(UTC) - timedelta(days=1),
        )
        link_discount(conn, f2_basic, seasonal)
        link_discount(conn, f3_basic, expired)

    def who(seat: str, first: str, last: str, passport: str) -> dict:
        return passenger_item(seat, first, last, passport)

    codes: dict[str, str] = {}
    with app.begin() as conn:
        codes["K1"] = book(
            conn,
            world.fare,
            [
                who("12A", "Анна", "Смирнова", "1000000001"),
                who("12B", "Борис", "Петров", "2000000001"),
            ],
            discount_id=world.discount,
        )
        pay(conn, codes["K1"])
        codes["K2"] = book(
            conn, world.refundable_fare, [who("1A", "Вера", "Иванова", "3000000001")]
        )
        pay(conn, codes["K2"])
        codes["K3"] = book(
            conn, world.fare, [who("12C", "Глеб", "Сидоров", "4000000001")]
        )
        codes["K4"] = book(
            conn, world.refundable_fare, [who("1B", "Дарья", "Фролова", "5000000001")]
        )
        pay(conn, codes["K4"])
        cancel(conn, codes["K4"])
        codes["K5"] = book(
            conn,
            f2_basic,
            [
                who("13A", "Анна", "Смирнова", "1000000001"),
                who("13B", "Егор", "Козлов", "6000000001"),
                who("13C", "Жанна", "Волкова", "7000000001"),
            ],
        )
        pay(conn, codes["K5"])
        codes["K6"] = book(
            conn, f2_flex, [who("2A", "Борис", "Петров", "2000000001")]
        )
        codes["K7"] = book(
            conn, f3_basic, [who("14A", "Вера", "Иванова", "3000000001")]
        )
        pay(conn, codes["K7"])
        codes["K8"] = book(conn, f3_business, [who("1A", "Глеб", "Сидоров", "4000000001")])
        pay(conn, codes["K8"])
        codes["K9"] = book(
            conn,
            f4_basic,
            [
                who("15A", "Дарья", "Фролова", "5000000001"),
                who("15B", "Егор", "Козлов", "6000000001"),
            ],
        )
        pay(conn, codes["K9"])
        codes["K10"] = book(
            conn,
            f5_basic,
            [
                who("16A", "Анна", "Смирнова", "1000000001"),
                who("16B", "Жанна", "Волкова", "7000000001"),
            ],
        )
        pay(conn, codes["K10"])
        conn.execute(text("SELECT refresh_analytics()"))

    with owner.begin() as conn:
        # Две неоплаченные брони старше порога отчёта: созданы два часа назад.
        conn.execute(
            text(
                "UPDATE bookings SET created_at = now() - interval '2 hours'"
                " WHERE booking_code IN (:k3, :k6)"
            ),
            {"k3": codes["K3"], "k6": codes["K6"]},
        )
        # История цены гибкого тарифа F1: 12000 → 13200 (+10 %) → 11880 (−10 %).
        for price in (13200, 11880):
            conn.execute(
                text("UPDATE flight_fares SET price = :price WHERE flight_fare_id = :id"),
                {"price": price, "id": world.refundable_fare},
            )
    return Ledger(
        world=world,
        f2=f2,
        f3=f3,
        f4=f4,
        f5=f5,
        f2_basic=f2_basic,
        f3_business=f3_business,
        f5_basic=f5_basic,
        seasonal=seasonal,
        codes=codes,
    )
