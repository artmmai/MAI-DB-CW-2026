"""Детерминированный генератор тестовых данных.

Результат зависит только от seed и текущего месяца: даты отсчитываются от точки
as_of — 14-го числа текущего месяца, — чтобы прошлые и будущие рейсы оставались
таковыми весь месяц, а два запуска с одним seed давали одинаковые данные.

Данные согласованы по построению: место на рейсе занято не более одним действующим
билетом, остаток мест тарифа равен квоте минус проданные, сумма платежа равна сумме
билетов, цена билета — цена тарифа на момент покупки. База всё равно проверяет каждое
правило при загрузке: строки, которые она отвергнет, попадут в отчёт загрузчика.
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from typing import NamedTuple

DEFAULT_SEED = 2026
DEMO_FLIGHTS = 40
BENCH_FLIGHTS = 600
DEMO_LOADS = (0.0, 0.1, 0.15, 0.2, 0.25, 0.3)
BENCH_LOADS = (0.3, 0.5, 0.7, 0.9, 1.0)

SALE_OPENS = timedelta(days=45)  # продажи открываются за 45 суток до вылета
BOOKING_CLOSES = timedelta(hours=2)  # бронирование закрывается за 2 часа до вылета
TURNAROUND = timedelta(hours=1)  # минимум между прилётом и следующим вылетом
PAUSE = timedelta(minutes=10)  # минимум между созданием брони, оплатой и возвратом
WINDOW_MINUTES = 120 * 24 * 60  # рейсы от as_of − 45 до as_of + 75 суток
DAY = timedelta(days=1)
SEAT_LETTERS = "ABCDEF"
BOOKING_CODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
WIDEBODY_CAPACITY = 250  # от этой вместимости появляются бизнес и первый класс

AIRPORTS = (
    ("SVO", "Шереметьево", "Москва"),
    ("LED", "Пулково", "Санкт-Петербург"),
    ("VVO", "Кневичи", "Владивосток"),
    ("OVB", "Толмачёво", "Новосибирск"),
    ("SVX", "Кольцово", "Екатеринбург"),
    ("KZN", "Казань", "Казань"),
    ("AER", "Адлер", "Сочи"),
    ("SIP", "Международный", "Симферополь"),
    ("IKT", "Иркутск", "Иркутск"),
    ("KGD", "Храброво", "Калининград"),
    ("REN", "Центральный", "Оренбург"),
    ("KRR", "Пашковский", "Краснодар"),
)

AIRCRAFT_MODELS = (
    ("Airbus A320", 180),
    ("Airbus A321", 220),
    ("Boeing 737-800", 189),
    ("Boeing 777-300ER", 402),
    ("Airbus A350-900", 325),
    ("Sukhoi Superjet 100", 87),
)

# Две буквы: номер рейса в схеме — буквенный код авиакомпании и 1–4 цифры.
AIRLINES = ("SU", "DP", "SI", "UR")
REGISTRATION_PREFIXES = ("VP", "VQ", "RA")


class Template(NamedTuple):
    """Шаблон тарифа и то, как он представлен в расписании."""

    class_name: str
    description: str
    name: str
    baggage_kg: int
    refundable: bool
    changeable: bool
    share: float  # доля мест самолёта
    multiplier: float  # множитель базовой цены рейса


TEMPLATES = (
    Template("Эконом", "Стандартное обслуживание", "Эконом Базовый", 10, False, False, 0.72, 1.0),
    Template("Эконом", "Стандартное обслуживание", "Эконом Гибкий", 20, True, True, 0.14, 1.35),
    Template("Бизнес", "Повышенная комфортность", "Бизнес", 30, True, True, 0.1, 2.6),
    Template("Первый", "Индивидуальное обслуживание", "Первый", 40, True, True, 0.04, 4.0),
)


class DiscountSpec(NamedTuple):
    """Скидка; сроки заданы в сутках от as_of."""

    name: str
    kind: str
    value: int
    start: int
    end: int


# Среди скидок есть истёкшая («Чёрная пятница») и ещё не начавшаяся («Новый год»).
DISCOUNTS = (
    DiscountSpec("Ранняя покупка", "percent", 15, -60, 60),
    DiscountSpec("Сезонная", "percent", 10, -20, 40),
    DiscountSpec("Скидка 2000", "fixed", 2000, -10, 30),
    DiscountSpec("Чёрная пятница", "percent", 25, -40, -30),
    DiscountSpec("Новый год", "percent", 20, 20, 50),
)

FIRST_NAMES = (
    "Александр", "Алексей", "Анна", "Антон", "Виктор", "Дарья", "Дмитрий", "Елена",
    "Иван", "Ирина", "Кирилл", "Людмила", "Максим", "Мария", "Михаил", "Наталья",
    "Николай", "Ольга", "Павел", "Полина", "Роман", "Светлана", "Сергей", "Татьяна",
    "Тимур", "Юлия",
)
LAST_NAMES = (
    "Абрамов", "Васильев", "Волков", "Громова", "Дмитриев", "Ершов", "Жукова", "Зайцев",
    "Иванов", "Козлов", "Лебедев", "Морозов", "Новиков", "Орлов", "Петров", "Романова",
    "Сидоров", "Смирнов", "Соколов", "Фёдоров", "Цветкова", "Чернов", "Шестакова", "Яковлев",
)

# Исход брони задаёт статус строки в трёх таблицах. После возврата бронь считается
# отменённой, а сам возврат виден по билетам и платежу — так же поступает cancel_booking.
BOOKING_STATUS = {
    "pending": "pending",
    "paid": "paid",
    "cancelled": "cancelled",
    "refunded": "cancelled",
}
TICKET_STATUS = {
    "pending": "reserved",
    "paid": "issued",
    "cancelled": "cancelled",
    "refunded": "refunded",
}
PAYMENT_STATUS = {
    "pending": "pending",
    "paid": "succeeded",
    "cancelled": "cancelled",
    "refunded": "refunded",
}


def default_as_of() -> datetime:
    """14-е число текущего месяца: опорная точка «сейчас» для набора данных."""
    now = datetime.now(UTC)
    return now.replace(day=14, hour=0, minute=0, second=0, microsecond=0)


@dataclass
class Dataset:
    """Строки всех таблиц. Порядок полей в словаре не важен: его задаёт схема строки."""

    airports: list[dict] = field(default_factory=list)
    aircraft: list[dict] = field(default_factory=list)
    service_classes: list[dict] = field(default_factory=list)
    ticket_templates: list[dict] = field(default_factory=list)
    discounts: list[dict] = field(default_factory=list)
    flights: list[dict] = field(default_factory=list)
    flight_fares: list[dict] = field(default_factory=list)
    fare_discounts: list[dict] = field(default_factory=list)
    passengers: list[dict] = field(default_factory=list)
    bookings: list[dict] = field(default_factory=list)
    tickets: list[dict] = field(default_factory=list)
    payments: list[dict] = field(default_factory=list)
    price_history: list[dict] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {name: len(getattr(self, name)) for name in type(self).__dataclass_fields__}

    def total(self) -> int:
        return sum(self.counts().values())

    @property
    def operational_size(self) -> int:
        """Записи в основных операционных таблицах."""
        return len(self.bookings) + len(self.tickets) + len(self.payments)


def generate_demo(seed: int = DEFAULT_SEED, as_of: datetime | None = None) -> Dataset:
    """Небольшой набор для демонстрации: все состояния, пограничные случаи, история цен."""
    return _generate(seed, as_of or default_as_of(), DEMO_FLIGHTS, 8, DEMO_LOADS, special=True)


def generate_bench(
    seed: int = DEFAULT_SEED, scale: float = 1.0, as_of: datetime | None = None
) -> Dataset:
    """Масштабируемый набор для замеров производительности: от 100 000 записей при scale = 1."""
    return _generate(
        seed,
        as_of or default_as_of(),
        max(2, round(BENCH_FLIGHTS * scale)),
        max(2, round(30 * scale)),
        BENCH_LOADS,
        special=False,
    )


@cache
def cabin_seats(capacity: int) -> tuple[str, ...]:
    """Места самолёта: 6 кресел в ряду, как в представлении v_flight_seat_map."""
    seats = []
    for row in range(1, capacity // 6 + 2):
        for offset, letter in enumerate(SEAT_LETTERS):
            if (row - 1) * 6 + offset + 1 > capacity:
                return tuple(seats)
            seats.append(f"{row}{letter}")
    return tuple(seats)


def _money(value) -> Decimal:
    """Денежная сумма с двумя знаками; округление как у numeric в PostgreSQL."""
    if isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return Decimal(str(round(float(value), 2))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _moment(rng: random.Random, start: datetime, end: datetime) -> datetime | None:
    """Случайный момент в [start, end) или None, если промежуток пуст."""
    if end <= start:
        return None
    return start + (end - start) * rng.random()


def _price_at(history: list[tuple[datetime, Decimal]], moment: datetime) -> Decimal:
    """Цена тарифа на момент времени по его истории."""
    price = history[0][1]
    for changed_at, value in history:
        if changed_at > moment:
            break
        price = value
    return price


def _generate(
    seed: int,
    as_of: datetime,
    flight_count: int,
    aircraft_count: int,
    loads: Sequence[float],
    special: bool,
) -> Dataset:
    generator = _Generator(seed, as_of, loads)
    generator.reference_data(aircraft_count)
    generator.schedule(flight_count, special)
    return generator.data


class _Generator:
    """Состояние генерации: источник случайности и накопленные строки."""

    def __init__(self, seed: int, as_of: datetime, loads: Sequence[float]) -> None:
        self.rng = random.Random(seed)
        self.as_of = as_of
        self.loads = loads
        self.data = Dataset()
        self.capacities: dict[int, int] = {}
        self.airport_ids: list[int] = []
        self.free_at: dict[int, datetime] = {}  # когда самолёт освобождается
        self.departures: set[tuple[str, datetime]] = set()  # номер рейса + время вылета
        self.booking_codes: set[str] = set()
        self.passports: set[str] = set()

    # ===== Справочники =====

    def reference_data(self, aircraft_count: int) -> None:
        rng, data = self.rng, self.data

        for airport_id, (iata, name, city) in enumerate(AIRPORTS, start=1):
            data.airports.append(
                {"airport_id": airport_id, "name": name, "city": city, "iata_code": iata}
            )
        self.airport_ids = [airport["airport_id"] for airport in data.airports]

        registrations = set()
        while len(data.aircraft) < aircraft_count:
            registration = f"{rng.choice(REGISTRATION_PREFIXES)}-B{rng.randrange(100, 1000)}"
            if registration in registrations:
                continue
            registrations.add(registration)
            model, capacity = AIRCRAFT_MODELS[len(data.aircraft) % len(AIRCRAFT_MODELS)]
            aircraft_id = len(data.aircraft) + 1
            self.capacities[aircraft_id] = capacity
            self.free_at[aircraft_id] = self.as_of - 46 * DAY
            data.aircraft.append(
                {
                    "aircraft_id": aircraft_id,
                    "model": model,
                    "registration_number": registration,
                    "capacity": capacity,
                }
            )

        class_ids: dict[str, int] = {}
        for template in TEMPLATES:
            if template.class_name not in class_ids:
                class_ids[template.class_name] = len(class_ids) + 1
                data.service_classes.append(
                    {
                        "service_class_id": class_ids[template.class_name],
                        "name": template.class_name,
                        "description": template.description,
                    }
                )
        for template_id, template in enumerate(TEMPLATES, start=1):
            data.ticket_templates.append(
                {
                    "template_id": template_id,
                    "service_class_id": class_ids[template.class_name],
                    "template_name": template.name,
                    "baggage_kg": template.baggage_kg,
                    "refundable": template.refundable,
                    "changeable": template.changeable,
                }
            )

        for discount_id, spec in enumerate(DISCOUNTS, start=1):
            data.discounts.append(
                {
                    "discount_id": discount_id,
                    "name": spec.name,
                    "discount_type": spec.kind,
                    "discount_value": Decimal(spec.value),
                    "start_date": self.as_of + spec.start * DAY,
                    "end_date": self.as_of + spec.end * DAY,
                }
            )

    # ===== Расписание =====

    def schedule(self, flight_count: int, special: bool) -> None:
        # Один самолёт не летает в двух рейсах сразу: следующий вылет — не раньше
        # часа после прилёта предыдущего рейса этого самолёта.
        plans: list[tuple[datetime, str | None]] = [
            (
                self.as_of - 45 * DAY + timedelta(minutes=self.rng.randrange(WINDOW_MINUTES)),
                None,
            )
            for _ in range(flight_count)
        ]
        if special:  # пограничные случаи для демонстрации
            plans[0] = (self.as_of + 5 * DAY, "empty")  # билеты не продавались
            plans[1] = (self.as_of + 10 * DAY, "sold_out")  # базовый тариф распродан
        plans.sort(key=lambda plan: plan[0])

        for flight_id, (slot, kind) in enumerate(plans, start=1):
            self._flight(flight_id, slot, kind)

    def _flight(self, flight_id: int, slot: datetime, kind: str | None) -> None:
        rng, data = self.rng, self.data
        departure_airport, arrival_airport = rng.sample(self.airport_ids, 2)
        aircraft_id = min(self.free_at, key=lambda key: (self.free_at[key], key))
        departure = max(slot, self.free_at[aircraft_id] + TURNAROUND)
        arrival = departure + timedelta(minutes=5 * rng.randrange(24, 109))
        self.free_at[aircraft_id] = arrival

        flight_number = f"{rng.choice(AIRLINES)}{rng.randrange(100, 10000)}"
        while (flight_number, departure) in self.departures:
            flight_number = f"{rng.choice(AIRLINES)}{rng.randrange(100, 10000)}"
        self.departures.add((flight_number, departure))
        data.flights.append(
            {
                "flight_id": flight_id,
                "flight_number": flight_number,
                "departure_airport_id": departure_airport,
                "arrival_airport_id": arrival_airport,
                "aircraft_id": aircraft_id,
                "departure_time": departure,
                "arrival_time": arrival,
            }
        )

        capacity = self.capacities[aircraft_id]
        hours = (arrival - departure).total_seconds() / 3600
        base_price = 3500 + 900 * hours + rng.uniform(-800, 800)
        fares = self._fares(flight_id, departure, capacity, base_price)

        load = 0.0 if kind == "empty" else self.loads[(flight_id - 1) % len(self.loads)]
        self._sell(flight_id, departure, fares, cabin_seats(capacity), load, kind == "sold_out")
        for fare in fares:
            data.flight_fares[fare["id"] - 1]["available_seats"] = fare["quota"] - fare["active"]

    def _fares(
        self, flight_id: int, departure: datetime, capacity: int, base_price: float
    ) -> list[dict]:
        """Тарифы рейса с историей цены; возвращает служебное состояние каждого тарифа."""
        rng, data = self.rng, self.data
        opened = departure - SALE_OPENS
        fares = []
        for template_id, template in enumerate(TEMPLATES, start=1):
            basic = template_id == 1
            widebody_only = template_id >= 3
            if widebody_only and capacity < WIDEBODY_CAPACITY:
                continue
            if not basic and rng.random() < 0.35:
                continue

            fare_id = len(data.flight_fares) + 1
            price = _money(base_price * template.multiplier)
            history = [(opened, price)]
            change_moments = sorted(
                moment
                for moment in (
                    _moment(rng, opened + DAY, departure - DAY)
                    for _ in range(rng.choice((0, 1, 1, 2, 3)))
                )
                if moment is not None
            )
            for changed_at in change_moments:
                price = _money(float(price) * rng.uniform(0.85, 1.15))
                history.append((changed_at, price))
            data.flight_fares.append(
                {
                    "flight_fare_id": fare_id,
                    "flight_id": flight_id,
                    "template_id": template_id,
                    "price": history[-1][1],
                    "available_seats": int(capacity * template.share),
                }
            )
            for changed_at, value in history:
                data.price_history.append(
                    {
                        "price_history_id": len(data.price_history) + 1,
                        "flight_fare_id": fare_id,
                        "price": value,
                        "changed_at": changed_at,
                    }
                )
            links = [d for d in data.discounts if rng.random() < 0.35]
            for discount in links:
                data.fare_discounts.append(
                    {"flight_fare_id": fare_id, "discount_id": discount["discount_id"]}
                )
            fares.append(
                {
                    "id": fare_id,
                    "quota": int(capacity * template.share),
                    "sold": 0,
                    "active": 0,
                    "history": history,
                    "refundable": template.refundable,
                    "links": links,
                }
            )
        return fares

    # ===== Продажи =====

    def _sell(
        self,
        flight_id: int,
        departure: datetime,
        fares: list[dict],
        cabin: tuple[str, ...],
        load: float,
        sell_out_basic: bool,
    ) -> None:
        opened = fares[0]["history"][0][0]
        departed = departure <= self.as_of
        if not departed and min(self.as_of, departure - BOOKING_CLOSES) <= opened:
            return  # продажи ещё не открыты

        target = fares[0]["quota"] if sell_out_basic else int(
            sum(fare["quota"] for fare in fares) * load
        )
        free_seats = list(cabin)
        sold = 0
        while sold < target:
            if sell_out_basic:
                fare = fares[0]
            else:
                options = [option for option in fares if option["sold"] < option["quota"]]
                if not options:
                    break
                fare = self.rng.choice(options)
            wanted = min(
                self.rng.choice((1, 1, 1, 2, 2, 3)),
                fare["quota"] - fare["sold"],
                target - sold,
            )
            if wanted > len(free_seats):
                break
            chosen = set(self.rng.sample(free_seats, wanted))
            free_seats = [seat for seat in free_seats if seat not in chosen]
            outcome = self._booking(
                flight_id, departure, fare, sorted(chosen), all_paid=sell_out_basic
            )
            fare["sold"] += wanted
            if outcome in ("pending", "paid"):
                fare["active"] += wanted  # отменённые и возвращённые места снова в запасе
            sold += wanted

    def _booking(
        self,
        flight_id: int,
        departure: datetime,
        fare: dict,
        seats: list[str],
        all_paid: bool = False,
    ) -> str:
        """Бронь с билетами и платежём; возвращает исход брони."""
        rng, data = self.rng, self.data
        opened = fare["history"][0][0]
        closes = departure - BOOKING_CLOSES
        departed = departure <= self.as_of
        refundable = fare["refundable"]

        if departed:
            created = _moment(rng, opened, closes)
            roll = rng.random()
            if roll < 0.85:
                outcome = "paid"
            elif roll < 0.92 or not refundable:
                outcome = "cancelled"
            else:
                outcome = "refunded"
        else:
            created = _moment(rng, opened, min(self.as_of, closes))
            roll = rng.random()
            if all_paid:  # распроданный тариф: отмен не было, иначе остались бы места
                outcome = "paid"
            elif roll < 0.3 and self.as_of < closes:
                outcome = "pending"  # не оплачена: создана в последние трое суток
                created = _moment(rng, max(opened, self.as_of - 3 * DAY), self.as_of)
            elif roll < 0.8:
                outcome = "paid"
            elif roll < 0.9 or not refundable:
                outcome = "cancelled"
            else:
                outcome = "refunded"

        booking_id = len(data.bookings) + 1
        code = "".join(rng.choices(BOOKING_CODE_ALPHABET, k=6))
        while code in self.booking_codes:
            code = "".join(rng.choices(BOOKING_CODE_ALPHABET, k=6))
        self.booking_codes.add(code)
        data.bookings.append(
            {
                "booking_id": booking_id,
                "booking_code": code,
                "created_at": created,
                "status": BOOKING_STATUS[outcome],
            }
        )

        # Оплата и возврат идут после создания брони, но не позже «сейчас»: для
        # будущего рейса это as_of, для отправившегося — момент вылета.
        latest = min(self.as_of, closes) + 2 * PAUSE
        paid_at = refunded_at = None
        if outcome in ("paid", "refunded"):
            paid_at = _moment(rng, created + PAUSE, latest - PAUSE)
            if outcome == "refunded":
                refunded_at = _moment(rng, paid_at + PAUSE, latest)

        price = _price_at(fare["history"], created)
        discount = None
        discount_amount = Decimal("0.00")
        applicable = [d for d in fare["links"] if d["start_date"] <= created < d["end_date"]]
        if applicable and rng.random() < 0.4:
            discount = rng.choice(applicable)
            if discount["discount_type"] == "percent":
                discount_amount = _money(price * discount["discount_value"] / 100)
            else:
                discount_amount = min(discount["discount_value"], price)

        for seat in seats:
            data.tickets.append(
                {
                    "ticket_id": len(data.tickets) + 1,
                    "booking_id": booking_id,
                    "passenger_id": self._passenger(),
                    "flight_id": flight_id,
                    "flight_fare_id": fare["id"],
                    "seat_number": seat,
                    "price": price,
                    "discount_id": discount["discount_id"] if discount else None,
                    "discount_amount": discount_amount,
                    "status": TICKET_STATUS[outcome],
                }
            )
        data.payments.append(
            {
                "payment_id": len(data.payments) + 1,
                "booking_id": booking_id,
                "amount": (price - discount_amount) * len(seats),
                "method": rng.choice(("card", "sbp")) if paid_at else None,
                "status": PAYMENT_STATUS[outcome],
                "created_at": created,
                "paid_at": paid_at,
                "refunded_at": refunded_at,
                "external_ref": f"op-{booking_id:08d}" if paid_at else None,
            }
        )
        return outcome

    def _passenger(self) -> int:
        """Новый пассажир; каждый пятый — уже летавший ранее."""
        rng, data = self.rng, self.data
        if data.passengers and rng.random() < 0.2:
            return rng.choice(data.passengers)["passenger_id"]
        passport = f"{rng.randrange(10**9, 10**10)}"
        while passport in self.passports:
            passport = f"{rng.randrange(10**9, 10**10)}"
        self.passports.add(passport)
        data.passengers.append(
            {
                "passenger_id": len(data.passengers) + 1,
                "first_name": rng.choice(FIRST_NAMES),
                "last_name": rng.choice(LAST_NAMES),
                "passport_number": passport,
            }
        )
        return data.passengers[-1]["passenger_id"]
