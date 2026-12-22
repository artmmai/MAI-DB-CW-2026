"""Отчёты: SQL-запросы из sql/queries на рукописных контрольных данных.

Расклад данных — в tests/ledger.py; ожидаемые числа здесь посчитаны вручную.
"""

import pytest

from builders import booking_payload
from ledger import Ledger, build_ledger

PERIOD = {"date_from": "2030-06-01", "date_to": "2030-07-31"}
JUNE = {"date_from": "2030-06-01", "date_to": "2030-06-30"}


@pytest.fixture
def ledger(mig_engine, app_engine) -> Ledger:
    return build_ledger(mig_engine, app_engine)


def report(api, key: str, **params) -> dict:
    response = api.get(f"/api/reports/{key}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def tuples(rows: list[dict], *columns: str) -> list[tuple]:
    """Строки отчёта — в кортежи по выбранным столбцам: время и коды броней случайны."""
    return [tuple(row[column] for column in columns) for row in rows]


def test_flight_search_offers_fares_with_enough_seats(api, ledger):
    forward = {"departure_iata": "SVO", "arrival_iata": "LED"}
    backward = {"departure_iata": "LED", "arrival_iata": "SVO"}
    columns = ("flight_fare_id", "template_name", "price", "available_seats")

    def found(**params) -> list[tuple]:
        return tuples(report(api, "flight_search", **params)["rows"], *columns)

    # F1: базовый 10 − 2 (K1) − 1 (K3) = 7; гибкий 5 − 1 (K2) = 4, место K4 вернулось.
    # Гибкий тариф подешевел до 11880: поиск показывает текущую цену.
    assert found(**forward, date="2030-06-01") == [
        (ledger.world.fare, "Базовый", "5000.00", 7),
        (ledger.world.refundable_fare, "Гибкий", "11880.00", 4),
    ]
    # Шестерым в гибком не хватает мест — остаётся базовый
    assert [offer[1] for offer in found(**forward, date="2030-06-01", passengers=6)] == [
        "Базовый"
    ]
    # F4 распродан: 0 из 2
    sold_out = report(
        api, "flight_search", departure_iata="SVO", arrival_iata="AER", date="2030-06-15"
    )
    assert sold_out["rows"] == []
    # F2: 10 − 3 (K5) = 7 и 5 − 1 (K6) = 4; F3: 10 − 1 (K7) = 9 и 4 − 1 (K8) = 3
    assert [offer[3] for offer in found(**forward, date="2030-06-02")] == [7, 4]
    assert [offer[3] for offer in found(**backward, date="2030-06-03")] == [9, 3]
    assert [offer[2] for offer in found(**backward, date="2030-06-03")] == [
        "6000.00",
        "25000.00",
    ]


def test_underloaded_flights_filter_groups_by_having(api, ledger):
    shape = (
        "flight_id",
        "departure_iata",
        "arrival_iata",
        "capacity",
        "seats_taken",
        "load_factor",
    )

    # Действующие билеты: F3 — 2 (K7, K8), F4 — 2 (K9); вместимость самолёта 180.
    low = report(api, "underloaded_flights", **JUNE, max_load_percent="1.5")["rows"]
    assert tuples(low, *shape) == [
        (ledger.f3, "LED", "SVO", 180, 2, "1.1"),
        (ledger.f4, "SVO", "AER", 180, 2, "1.1"),
    ]
    # Порог 2,5 % добавляет F1 (K1, K2, K3 — 4 места) и F2 (K5, K6 — 4 места)
    higher = report(api, "underloaded_flights", **JUNE, max_load_percent="2.5")["rows"]
    assert tuples(higher, "flight_id", "load_factor") == [
        (ledger.f3, "1.1"),
        (ledger.f4, "1.1"),
        (ledger.world.flight, "2.2"),
        (ledger.f2, "2.2"),
    ]


def test_top_routes_rank_routes_inside_each_month(api, ledger):
    shape = (
        "route_rank",
        "departure_iata",
        "arrival_iata",
        "tickets_sold",
        "revenue",
        "prev_revenue",
        "revenue_change_pct",
    )

    def ranking(top: int) -> list[tuple]:
        rows = report(api, "top_routes", **PERIOD, top=top)["rows"]
        return [(row["month"][:7], *tuple(row[column] for column in shape)) for row in rows]

    # Июнь: SVO→LED 9000 + 12000 + 15000 = 36000; LED→SVO 6000 + 25000 = 31000;
    #       SVO→AER 2 × 8000 = 16000. Июль: LED→SVO 2 × 6000 = 12000 — на 61,3 % меньше.
    assert ranking(2) == [
        ("2030-06", 1, "SVO", "LED", 6, "36000.00", None, None),
        ("2030-06", 2, "LED", "SVO", 2, "31000.00", None, None),
        ("2030-07", 1, "LED", "SVO", 2, "12000.00", "31000.00", "-61.3"),
    ]
    assert [row[:4] for row in ranking(1)] == [
        ("2030-06", 1, "SVO", "LED"),
        ("2030-07", 1, "LED", "SVO"),
    ]


def test_top_routes_follow_the_refresh_of_the_materialized_view(api, ledger):
    def july() -> tuple:
        rows = report(api, "top_routes", **PERIOD, top=1)["rows"]
        return tuples(rows, "tickets_sold", "revenue")[-1]

    created = api.post("/api/bookings", json=booking_payload(ledger.f5_basic, ["17A"]))
    assert created.status_code == 201, created.text
    paid = api.post(f"/api/bookings/{created.json()['booking_code']}/pay", json={"method": "card"})
    assert paid.status_code == 200, paid.text

    assert july() == (2, "12000.00")  # представление ещё не пересчитано
    assert api.post("/api/reports/refresh").status_code == 204
    assert july() == (3, "18000.00")


def test_unpaid_bookings_are_old_and_never_paid(api, ledger):
    # K3 и K6 ждут два часа. K4 оплачена и возвращена — в список не входит.
    rows = report(api, "unpaid_bookings", older_than_minutes=30)["rows"]
    found = tuples(rows, "booking_code", "ticket_count", "total_amount", "payment_status")
    assert sorted(found) == sorted(
        [
            (ledger.codes["K3"], 1, "5000.00", "pending"),
            (ledger.codes["K6"], 1, "12000.00", "pending"),
        ]
    )
    assert report(api, "unpaid_bookings", older_than_minutes=180)["rows"] == []


def test_unused_discounts_are_active_linked_and_never_applied(api, ledger):
    # «Ранняя покупка» стоит в билетах K1, «Истёкшая» не действует. Осталась «Сезонная».
    rows = report(api, "unused_discounts")["rows"]
    columns = (
        "discount_id",
        "name",
        "discount_type",
        "discount_value",
        "linked_fares",
        "seats_available",
    )

    assert tuples(rows, *columns) == [(ledger.seasonal, "Сезонная", "percent", "5.00", 1, 7)]


def test_price_dynamics_compares_each_price_with_the_previous(api, ledger):
    rows = report(api, "price_dynamics", flight_fare_id=ledger.world.refundable_fare)["rows"]

    assert tuples(rows, "price", "previous_price", "price_change", "change_percent") == [
        ("12000.00", None, None, None),
        ("13200.00", "12000.00", "1200.00", "10.00"),
        ("11880.00", "13200.00", "-1320.00", "-10.00"),
    ]


def test_revenue_running_total_by_departure_date(api, ledger):
    rows = report(api, "revenue_running_total", **PERIOD)["rows"]

    assert tuples(rows, "dep_date", "tickets_sold", "revenue", "running_total") == [
        ("2030-06-01", 3, "21000.00", "21000.00"),  # K1 9000 + K2 12000
        ("2030-06-02", 3, "15000.00", "36000.00"),  # K5
        ("2030-06-03", 2, "31000.00", "67000.00"),  # K7 6000 + K8 25000
        ("2030-06-15", 2, "16000.00", "83000.00"),  # K9
        ("2030-07-05", 2, "12000.00", "95000.00"),  # K10
    ]


def test_sales_by_route_shares_the_revenue(api, ledger):
    rows = report(api, "sales_by_route", **PERIOD)["rows"]
    columns = (
        "departure_iata",
        "arrival_iata",
        "tickets_sold",
        "flights",
        "revenue",
        "avg_ticket_price",
        "revenue_share",
    )

    # Всего 95000. Доли: 43000 / 95000 = 45,26 %; 36000 — 37,89 %; 16000 — 16,84 %.
    assert tuples(rows, *columns) == [
        ("LED", "SVO", 4, 2, "43000.00", "10750.00", "45.26"),
        ("SVO", "LED", 6, 2, "36000.00", "6000.00", "37.89"),
        ("SVO", "AER", 2, 1, "16000.00", "8000.00", "16.84"),
    ]


def test_demand_by_class(api, ledger):
    rows = report(api, "demand_by_class", **PERIOD)["rows"]
    columns = (
        "service_class",
        "tickets_sold",
        "revenue",
        "avg_ticket_price",
        "tickets_share",
        "revenue_share",
    )

    # Эконом: 11 билетов на 70000, средний чек 70000 / 11 = 6363,64. Бизнес: 1 билет.
    assert tuples(rows, *columns) == [
        ("Эконом", 11, "70000.00", "6363.64", "91.67", "73.68"),
        ("Бизнес", 1, "25000.00", "25000.00", "8.33", "26.32"),
    ]


def test_frequent_flyers_have_enough_paid_flights(api, ledger):
    columns = ("first_name", "last_name", "flights", "total_spent")

    # Анна: K1 (4500), K5 (5000), K10 (6000). Вера: K2, K7. Егор: K5, K9. Жанна: K5, K10.
    # При равном числе перелётов — по фамилии: Волкова, Иванова, Козлов.
    flyers = report(api, "frequent_flyers", **PERIOD)["rows"]
    assert tuples(flyers, *columns) == [
        ("Анна", "Смирнова", 3, "15500.00"),
        ("Жанна", "Волкова", 2, "11000.00"),
        ("Вера", "Иванова", 2, "18000.00"),
        ("Егор", "Козлов", 2, "13000.00"),
    ]
    regulars = report(api, "frequent_flyers", **PERIOD, min_flights=3)["rows"]
    assert tuples(regulars, *columns) == [("Анна", "Смирнова", 3, "15500.00")]


def test_passenger_history_lists_tickets_in_flight_order(api, ledger):
    names = {code: name for name, code in ledger.codes.items()}
    columns = (
        "departure_iata",
        "arrival_iata",
        "booking_code",
        "booking_status",
        "seat_number",
        "price",
        "discount_amount",
        "ticket_status",
    )

    def history(passport: str) -> list[tuple]:
        rows = report(api, "passenger_history", passport_number=passport)["rows"]
        booked = [
            (day, *row[:2], names[row[2]], *row[3:])
            for day, row in zip(
                (row["departure_time"][:10] for row in rows), tuples(rows, *columns), strict=True
            )
        ]
        return booked

    # Анна: F1 со скидкой 10 %, F2, F5 — всё оплачено.
    assert history("1000000001") == [
        ("2030-06-01", "SVO", "LED", "K1", "paid", "12A", "5000.00", "500.00", "issued"),
        ("2030-06-02", "SVO", "LED", "K5", "paid", "13A", "5000.00", "0.00", "issued"),
        ("2030-07-05", "LED", "SVO", "K10", "paid", "16A", "6000.00", "0.00", "issued"),
    ]
    # Дарья: K4 возвращена, K9 оплачена.
    assert history("5000000001") == [
        ("2030-06-01", "SVO", "LED", "K4", "cancelled", "1B", "12000.00", "0.00", "refunded"),
        ("2030-06-15", "SVO", "AER", "K9", "paid", "15A", "8000.00", "0.00", "issued"),
    ]
    assert history("9999999999") == []
    wrong_format = api.get("/api/reports/passenger_history", params={"passport_number": "1"})
    assert wrong_format.status_code == 422
    assert wrong_format.json()["detail"][0]["loc"] == ["query", "passport_number"]


def test_report_list_and_parameter_errors(api):
    listed = api.get("/api/reports").json()
    by_key = {item["key"]: item for item in listed}

    assert by_key["top_routes"]["parameters"] == [
        {"name": "date_from", "required": True, "default": None},
        {"name": "date_to", "required": True, "default": None},
        {"name": "top", "required": False, "default": 3},
    ]
    assert by_key["unused_discounts"]["parameters"] == []

    missing_report = api.get("/api/reports/no_such_report")
    assert (missing_report.status_code, missing_report.json()["code"]) == (404, "not_found")
    missing_param = api.get("/api/reports/top_routes", params={"date_from": "2030-06-01"})
    assert (missing_param.status_code, missing_param.json()["detail"][0]["loc"]) == (
        422,
        ["query", "date_to"],
    )
    reversed_period = api.get(
        "/api/reports/top_routes", params={"date_from": "2030-06-01", "date_to": "2030-01-01"}
    )
    assert reversed_period.status_code == 422
    unknown_param = api.get("/api/reports/unused_discounts", params={"date_from": "2030-06-01"})
    assert unknown_param.status_code == 422
