"""Брони через REST API: создание, отказы, оплата, отмена, список, журнал изменений."""

from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from app.db.errors import DomainError
from app.services import bookings
from builders import booking_payload, flight_payload

PERSON = {"first_name": "Иван", "last_name": "Иванов", "passport_number": "1234567890"}
ANOTHER = PERSON | {"passport_number": "1234567891"}


def book(api, fare: int, *seats: str, discount: int | None = None) -> str:
    """Создаёт бронь через API и возвращает её код."""
    response = api.post("/api/bookings", json=booking_payload(fare, seats, discount))
    assert response.status_code == 201, response.text
    return response.json()["booking_code"]


def pay(api, code: str, method: str = "card", **extra):
    return api.post(f"/api/bookings/{code}/pay", json={"method": method, **extra})


def cancel(api, code: str):
    return api.post(f"/api/bookings/{code}/cancel")


def booking_request(*passengers: dict, fare: int = 1) -> dict:
    """Тело запроса на бронирование по тарифу и списку пассажиров."""
    return {"flight_fare_id": fare, "passengers": list(passengers)}


def refused(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def fare_available(api, flight: int, fare: int) -> int:
    fares = api.get(f"/api/flights/{flight}/fares").json()
    return next(row for row in fares if row["flight_fare_id"] == fare)["available_seats"]


def test_booking_reserves_seats_and_waits_for_payment(api, world):
    response = api.post(
        "/api/bookings", json=booking_payload(world.fare, ["12A", "12B"], world.discount)
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "pending"
    tickets = body["tickets"]
    assert [
        (ticket["seat_number"], ticket["price"], ticket["discount_amount"], ticket["status"])
        for ticket in tickets
    ] == [("12A", "5000.00", "500.00", "reserved"), ("12B", "5000.00", "500.00", "reserved")]
    assert [ticket["passenger"]["passport_number"] for ticket in tickets] == [
        "0000000001",
        "0000000002",
    ]
    assert body["payment"] == {
        "amount": "9000.00",
        "method": None,
        "status": "pending",
        "paid_at": None,
        "refunded_at": None,
        "external_ref": None,
    }
    assert api.get(f"/api/bookings/{body['booking_code']}").json() == body
    assert fare_available(api, world.flight, world.fare) == 8


@pytest.mark.parametrize(
    "payload",
    [
        booking_request(),
        booking_request({"seat": "12A", **PERSON}, {"seat": "12A", **ANOTHER}),
        booking_request({"seat": "12A", **PERSON}, {"seat": "12B", **PERSON}),
        booking_request({"seat": "01A", **PERSON}),
        booking_request({"seat": "12A", **PERSON, "passport_number": "1"}),
        booking_request({"seat": "12A", **PERSON}) | {"extra": 1},
        booking_request({"seat": "12A", "first_name": "Иван"}),
        {"passengers": [{"seat": "12A", **PERSON}]},
    ],
    ids=[
        "empty",
        "same-seat",
        "same-passenger",
        "seat-format",
        "passport-format",
        "unknown-field",
        "no-last-name",
        "no-fare",
    ],
)
def test_invalid_booking_request_is_rejected_before_the_database(api, payload):
    response = api.post("/api/bookings", json=payload)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][0] == "body"


def test_booking_refusals_come_from_the_database_with_a_code(api, world):
    book(api, world.fare, "12A")

    taken = api.post("/api/bookings", json=booking_payload(world.refundable_fare, ["12A"]))
    refused(taken, 409, "seat_taken")

    outside = api.post("/api/bookings", json=booking_payload(world.fare, ["31A"]))
    refused(outside, 422, "seat_not_in_cabin")

    unlinked = api.post(
        "/api/bookings", json=booking_payload(world.fare, ["12B"], world.discount + 500)
    )
    refused(unlinked, 422, "discount_not_applicable")

    no_fare = api.post("/api/bookings", json=booking_payload(world.fare + 500, ["12B"]))
    refused(no_fare, 404, "not_found")


def test_last_seat_is_sold_once(api, world):
    economy = api.get("/api/service-classes").json()[0]["service_class_id"]
    template = api.post(
        "/api/ticket-templates",
        json={
            "service_class_id": economy,
            "template_name": "Промо",
            "baggage_kg": 0,
            "refundable": False,
            "changeable": False,
        },
    ).json()["template_id"]
    single = api.post(
        f"/api/flights/{world.flight}/fares",
        json={"template_id": template, "price": "3000.00", "available_seats": 1},
    ).json()["flight_fare_id"]

    book(api, single, "12A")

    refused(
        api.post("/api/bookings", json=booking_payload(single, ["12B"])),
        409,
        "seats_unavailable",
    )


def test_paid_non_refundable_booking_keeps_money(api, world):
    code = book(api, world.fare, "12A")

    assert pay(api, code, "cash").status_code == 422
    paid = pay(api, code, external_ref="op-42")

    assert paid.status_code == 200, paid.text
    body = paid.json()
    assert body["status"] == "paid"
    assert {ticket["status"] for ticket in body["tickets"]} == {"issued"}
    payment = body["payment"]
    assert (payment["status"], payment["method"], payment["external_ref"]) == (
        "succeeded",
        "card",
        "op-42",
    )
    assert payment["paid_at"] is not None

    refused(pay(api, code), 409, "booking_not_pending")
    refused(cancel(api, code), 409, "fare_non_refundable")
    assert api.get(f"/api/bookings/{code}").json()["status"] == "paid"


def test_paid_refundable_booking_is_refunded_on_cancel(api, world):
    code = book(api, world.refundable_fare, "1A")
    pay(api, code, "sbp")

    cancelled = cancel(api, code)

    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["status"] == "cancelled"
    assert {ticket["status"] for ticket in body["tickets"]} == {"refunded"}
    assert body["payment"]["status"] == "refunded"
    assert body["payment"]["refunded_at"] is not None

    refused(cancel(api, code), 409, "booking_already_cancelled")
    refused(pay(api, code, "sbp"), 409, "booking_not_pending")
    assert fare_available(api, world.flight, world.refundable_fare) == 5  # место вернулось


def test_unpaid_cancel_frees_seats_without_money(api, world):
    code = book(api, world.fare, "12A", "12B")

    cancelled = cancel(api, code)

    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["status"] == "cancelled"
    assert {ticket["status"] for ticket in body["tickets"]} == {"cancelled"}
    assert body["payment"]["status"] == "cancelled"
    assert fare_available(api, world.flight, world.fare) == 10


def test_unknown_booking_is_not_found(api):
    refused(api.get("/api/bookings/NOCODE"), 404, "not_found")
    refused(pay(api, "NOCODE"), 404, "not_found")
    refused(cancel(api, "NOCODE"), 404, "not_found")


def test_booking_of_departed_flight_cannot_be_cancelled(api, world):
    yesterday = datetime.now(UTC) - timedelta(days=1)
    flight = api.post(
        "/api/flights",
        json=flight_payload(
            world.aircraft, world.departure_airport, world.arrival_airport, yesterday
        ),
    ).json()
    fare = api.post(
        f"/api/flights/{flight['flight_id']}/fares",
        json={
            "template_id": world.refundable_template,
            "price": "9000.00",
            "available_seats": 3,
        },
    ).json()["flight_fare_id"]
    code = book(api, fare, "1A")
    pay(api, code)

    refused(cancel(api, code), 409, "flight_departed")


def test_booking_list_filters_sorts_and_pages(api, world):
    paid = book(api, world.fare, "12A")
    pay(api, paid)
    waiting = book(api, world.fare, "12B", "12C")
    dropped = book(api, world.fare, "12D")
    cancel(api, dropped)
    refunded = book(api, world.refundable_fare, "1A")
    pay(api, refunded)
    cancel(api, refunded)
    everything = sorted([paid, waiting, dropped, refunded])

    def listing(**params) -> dict:
        response = api.get("/api/bookings", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def codes(page: dict) -> list[str]:
        return [item["booking_code"] for item in page["items"]]

    page = listing()
    assert (page["total"], page["page"], page["limit"]) == (4, 1, 20)
    assert sorted(codes(page)) == everything

    assert codes(listing(status="paid")) == [paid]
    assert codes(listing(status="pending")) == [waiting]
    assert sorted(codes(listing(status="cancelled"))) == sorted([dropped, refunded])
    assert codes(listing(payment_status="refunded")) == [refunded]
    assert codes(listing(payment_status="cancelled")) == [dropped]

    # Сумма считается по действующим билетам: у отменённых она нулевая.
    asc = listing(sort="total_amount", order="asc")
    assert codes(asc) == [dropped, refunded, paid, waiting]
    assert codes(listing(sort="total_amount")) == [waiting, paid, dropped, refunded]
    assert codes(listing(sort="status", order="asc")) == [dropped, refunded, paid, waiting]

    first, second = listing(limit=3), listing(limit=3, page=2)
    assert (len(first["items"]), first["total"], first["page"], first["limit"]) == (3, 4, 1, 3)
    assert (len(second["items"]), second["total"]) == (1, 4)
    assert sorted(codes(first) + codes(second)) == everything
    assert listing(limit=3, page=5)["items"] == []

    # Сортировка по коду и фильтры по дате создания — по столбцам самой брони
    assert codes(listing(sort="booking_code", order="asc")) == everything
    hour_ago = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    assert listing(created_from=hour_ago)["total"] == 4
    assert listing(created_to=hour_ago) == {"items": [], "total": 0, "page": 1, "limit": 20}


def test_history_of_unknown_booking_is_not_found(app_engine):
    with pytest.raises(DomainError) as error:
        bookings.history(app_engine, "NOCODE")

    assert error.value.status_code == 404


def test_booking_history_collects_the_audit_log_of_one_booking(api, world, app_engine):
    code = book(api, world.refundable_fare, "1A", "1B")
    pay(api, code)
    cancel(api, code)
    other = book(api, world.fare, "12A")  # другая бронь: её записи сюда не попадают

    entries = bookings.history(app_engine, code)

    # Создание добавило бронь, платёж и два билета; оплата и возврат изменили каждую
    # из этих четырёх строк ещё по разу: билеты — два раза по два.
    assert Counter((entry.table_name, entry.operation) for entry in entries) == Counter({
        ("bookings", "INSERT"): 1,
        ("payments", "INSERT"): 1,
        ("tickets", "INSERT"): 2,
        ("bookings", "UPDATE"): 2,
        ("payments", "UPDATE"): 2,
        ("tickets", "UPDATE"): 4,
    })
    changed = [entry.changed_at for entry in entries]
    assert changed == sorted(changed)
    tickets = {entry.row_pk for entry in entries if entry.table_name == "tickets"}
    assert tickets == {
        ticket["ticket_id"] for ticket in api.get(f"/api/bookings/{code}").json()["tickets"]
    }
    assert tickets.isdisjoint(
        ticket["ticket_id"] for ticket in api.get(f"/api/bookings/{other}").json()["tickets"]
    )


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"sort": "1 + 1"}, "sort"),  # сортировка только по разрешённым полям
        ({"sort": "booking_id"}, "sort"),
        ({"order": "up"}, "order"),
        ({"status": "refunded"}, "status"),
        ({"page": 0}, "page"),
        ({"limit": 101}, "limit"),
        ({"created_from": "yesterday"}, "created_from"),
    ],
)
def test_booking_list_rejects_unknown_sort_field_and_bad_values(api, params, field):
    response = api.get("/api/bookings", params=params)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", field]
