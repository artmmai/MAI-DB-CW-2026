"""Рейсы и тарифы через REST API."""

from datetime import timedelta

import pytest

from builders import BASE, booking_payload, flight_payload

LATER = BASE + timedelta(days=5)


def refused(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def new_flight_payload(world, hours: float = 2.5, **changes) -> dict:
    """Корректный рейс SVO → LED через пять дней после world.flight; изменения поверх."""
    return flight_payload(
        world.aircraft, world.departure_airport, world.arrival_airport, LATER, hours=hours
    ) | changes


def new_flight(api, world, **changes) -> dict:
    response = api.post("/api/flights", json=new_flight_payload(world, **changes))
    assert response.status_code == 201, response.text
    return response.json()


def test_flight_goes_through_the_whole_cycle(api, world):
    created = new_flight(api, world)
    flight_id = created["flight_id"]
    assert (created["departure_iata"], created["arrival_iata"]) == ("SVO", "LED")
    assert api.get(f"/api/flights/{flight_id}").json() == created

    moved = api.patch(
        f"/api/flights/{flight_id}",
        json={
            "departure_time": (LATER + timedelta(days=1)).isoformat(),
            "arrival_time": (LATER + timedelta(days=1, hours=3)).isoformat(),
        },
    )
    assert moved.status_code == 200, moved.text
    assert api.patch(f"/api/flights/{flight_id}", json={}).json() == moved.json()

    assert api.delete(f"/api/flights/{flight_id}").status_code == 204
    assert api.get(f"/api/flights/{flight_id}").status_code == 404
    assert api.delete(f"/api/flights/{flight_id}").status_code == 404


def test_invalid_flight_is_rejected_before_the_database(api, world):
    requests = {
        "time-order": new_flight_payload(world, hours=0),  # прилёт не позже вылета
        "same-airports": new_flight_payload(world, arrival_airport_id=world.departure_airport),
        "number-format": new_flight_payload(world, flight_number="SU12345"),
        "number-lowercase": new_flight_payload(world, flight_number="su1500"),
        "unknown-field": new_flight_payload(world, extra=1),
    }
    for name, request in requests.items():
        response = api.post("/api/flights", json=request)
        assert response.status_code == 422, name
        assert response.json()["detail"][0]["loc"][0] == "body", name


def test_flight_conflicts_with_existing_data(api, world):
    unknown_plane = api.post("/api/flights", json=new_flight_payload(world, aircraft_id=999999))
    refused(unknown_plane, 422, "related_not_found")
    unknown_airport = api.post(
        "/api/flights", json=new_flight_payload(world, departure_airport_id=999999)
    )
    refused(unknown_airport, 422, "related_not_found")

    # world.flight летит на том же самолёте с 08:00; вылет в 09:00 пересекается
    overlapping = api.post(
        "/api/flights",
        json=flight_payload(
            world.aircraft, world.departure_airport, world.arrival_airport,
            BASE + timedelta(hours=1),
        ),
    )
    refused(overlapping, 409, "aircraft_busy")

    other_plane = api.post(
        "/api/aircraft",
        json={"model": "Airbus A321", "registration_number": "VQ-BTH", "capacity": 220},
    ).json()["aircraft_id"]
    first = new_flight(api, world)
    same_number_and_time = api.post(
        "/api/flights", json=new_flight_payload(world, aircraft_id=other_plane)
    )
    refused(same_number_and_time, 409, "already_exists")

    # Связи полей проверяются на цельных данных: перенос одного времени ломает порядок
    broken = api.patch(
        f"/api/flights/{first['flight_id']}", json={"arrival_time": LATER.isoformat()}
    )
    assert broken.status_code == 422
    assert broken.json()["detail"][0]["loc"][0] == "body"
    assert api.get(f"/api/flights/{first['flight_id']}").json() == first


def test_flight_with_tickets_cannot_be_deleted(api, world):
    api.post("/api/bookings", json=booking_payload(world.fare, ["12A"]))

    refused(api.delete(f"/api/flights/{world.flight}"), 409, "in_use")


def test_schedule_filters_by_route_and_dates(api, world):
    july = LATER + timedelta(days=40)
    new_flight(
        api,
        world,
        departure_time=july.isoformat(),
        arrival_time=(july + timedelta(hours=3)).isoformat(),
    )

    def page(**params) -> dict:
        response = api.get("/api/flights", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    everything = page()
    assert everything["total"] == 2
    assert [flight["departure_iata"] for flight in everything["items"]] == ["SVO", "SVO"]
    assert page(departure_iata="SVO")["total"] == 2
    assert page(arrival_iata="LED", date_from="2030-06-01", date_to="2030-06-01")["total"] == 1
    assert page(date_from="2030-07-16")["total"] == 1
    assert page(date_to="2030-05-31")["total"] == 0
    assert page(limit=1, page=2)["items"] == [everything["items"][1]]

    assert api.get("/api/flights", params={"departure_iata": "moscow"}).status_code == 422
    assert api.get("/api/flights", params={"limit": 0}).status_code == 422


def test_search_offers_fares_with_enough_seats(api, world):
    route = {"departure_iata": "SVO", "arrival_iata": "LED", "date": "2030-06-01"}
    columns = ("flight_fare_id", "template_name", "price", "available_seats")

    def offers(**params) -> list[tuple]:
        response = api.get("/api/flights/search", params=route | params)
        assert response.status_code == 200, response.text
        return [tuple(row[column] for column in columns) for row in response.json()]

    assert offers() == [
        (world.fare, "Базовый", "5000.00", 10),
        (world.refundable_fare, "Гибкий", "12000.00", 5),
    ]
    # Для компании из 6 человек остаётся только базовый тариф: в гибком пять мест
    assert [offer[1] for offer in offers(passengers=6)] == ["Базовый"]
    another_day = api.get("/api/flights/search", params=route | {"date": "2030-06-02"})
    assert another_day.json() == []

    without_date = {"departure_iata": "SVO", "arrival_iata": "LED"}
    missing = api.get("/api/flights/search", params=without_date)
    assert missing.status_code == 422
    assert missing.json()["detail"][0]["loc"] == ["query", "date"]
    for passengers in (0, 10):  # больше мест, чем бывает в одной брони
        wrong = api.get("/api/flights/search", params=route | {"passengers": passengers})
        assert wrong.status_code == 422


def test_seat_map_lists_the_cabin_and_its_occupancy(api, world):
    seats = api.get(f"/api/flights/{world.flight}/seats")

    assert seats.status_code == 200, seats.text
    assert len(seats.json()) == 180
    assert [seat["seat_number"] for seat in seats.json()[:3]] == ["1A", "1B", "1C"]
    assert seats.json()[-1] == {"seat_number": "30F", "taken": False}

    api.post("/api/bookings", json=booking_payload(world.fare, ["12A"]))
    taken = [
        seat["seat_number"]
        for seat in api.get(f"/api/flights/{world.flight}/seats").json()
        if seat["taken"]
    ]
    assert taken == ["12A"]
    assert api.get("/api/flights/999999/seats").status_code == 404


def test_fare_price_change_is_logged_in_history(api, world):
    fares = api.get(f"/api/flights/{world.flight}/fares").json()
    assert [(fare["template_name"], fare["service_class"], fare["price"]) for fare in fares] == [
        ("Базовый", "Эконом", "5000.00"),
        ("Гибкий", "Эконом", "12000.00"),
    ]

    changed = api.patch(f"/api/fares/{world.fare}", json={"price": "5500.00"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["price"] == "5500.00"
    assert api.patch(f"/api/fares/{world.fare}", json={"price": "-1"}).status_code == 422

    history = api.get(
        "/api/reports/price_dynamics", params={"flight_fare_id": world.fare}
    ).json()["rows"]
    assert [
        (row["price"], row["previous_price"], row["change_percent"]) for row in history
    ] == [("5000.00", None, None), ("5500.00", "5000.00", "10.00")]

    duplicate = api.post(
        f"/api/flights/{world.flight}/fares",
        json={"template_id": world.template, "price": "6000.00", "available_seats": 5},
    )
    refused(duplicate, 409, "already_exists")


def test_fare_is_created_updated_and_deleted(api, world):
    economy = api.get("/api/service-classes").json()[0]["service_class_id"]
    template = api.post(
        "/api/ticket-templates",
        json={
            "service_class_id": economy,
            "template_name": "Люкс",
            "baggage_kg": 40,
            "refundable": True,
            "changeable": True,
        },
    ).json()["template_id"]
    payload = {"template_id": template, "price": "20000.00", "available_seats": 3}

    created = api.post(f"/api/flights/{world.flight}/fares", json=payload)
    assert created.status_code == 201, created.text
    fare = created.json()
    assert (fare["template_name"], fare["service_class"], fare["refundable"]) == (
        "Люкс",
        "Эконом",
        True,
    )
    assert api.get(f"/api/fares/{fare['flight_fare_id']}").json() == fare

    slimmed = api.patch(f"/api/fares/{fare['flight_fare_id']}", json={"available_seats": 2})
    assert slimmed.json() == {**fare, "available_seats": 2}

    refused(api.post("/api/flights/999999/fares", json=payload), 404, "not_found")
    orphan = api.post(
        f"/api/flights/{world.flight}/fares", json=payload | {"template_id": 999999}
    )
    refused(orphan, 422, "related_not_found")

    assert api.delete(f"/api/fares/{fare['flight_fare_id']}").status_code == 204
    assert api.delete(f"/api/fares/{fare['flight_fare_id']}").status_code == 404

    api.post("/api/bookings", json=booking_payload(world.fare, ["12A"]))
    refused(api.delete(f"/api/fares/{world.fare}"), 409, "in_use")


@pytest.mark.parametrize("url", ["/api/fares/999999", "/api/flights/999999"])
def test_unknown_flight_and_fare_are_not_found(api, url):
    assert api.get(url).status_code == 404
