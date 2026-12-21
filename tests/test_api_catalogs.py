"""Справочники через REST API: одинаковый цикл записей для пяти справочников."""

import pytest

from builders import booking_payload

# url, корректная запись, запись с занятым уникальным значением, некорректная запись,
# частичное обновление, имя ключа, запись на которую ссылаются другие таблицы.
CATALOGS = [
    pytest.param(
        "/api/airports",
        {"name": "Домодедово", "city": "Москва", "iata_code": "DME"},
        {"name": "Шереметьево-2", "city": "Москва", "iata_code": "SVO"},
        {"name": "Домодедово", "city": "Москва", "iata_code": "moscow"},
        {"city": "Долгопрудный"},
        "airport_id",
        lambda api, world: world.departure_airport,
        id="airports",
    ),
    pytest.param(
        "/api/aircraft",
        {"model": "Boeing 737-800", "registration_number": "VQ-BTH", "capacity": 189},
        {"model": "Airbus A321", "registration_number": "VP-BLL", "capacity": 220},
        {"model": "Boeing 737-800", "registration_number": "VQ-BTH", "capacity": 0},
        {"capacity": 200},
        "aircraft_id",
        lambda api, world: world.aircraft,
        id="aircraft",
    ),
    pytest.param(
        "/api/service-classes",
        {"name": "Бизнес", "description": "Повышенная комфортность"},
        {"name": "Эконом", "description": "Другое описание"},
        {"name": "Бизнес", "description": ""},
        {"description": "Ещё комфортнее"},
        "service_class_id",
        lambda api, world: api.get("/api/service-classes").json()[0]["service_class_id"],
        id="service-classes",
    ),
    pytest.param(
        "/api/ticket-templates",
        {
            "service_class_id": 1,
            "template_name": "Люкс",
            "baggage_kg": 40,
            "refundable": True,
            "changeable": True,
        },
        {
            "service_class_id": 1,
            "template_name": "Базовый",
            "baggage_kg": 10,
            "refundable": False,
            "changeable": False,
        },
        {
            "service_class_id": 1,
            "template_name": "Люкс",
            "baggage_kg": -1,
            "refundable": True,
            "changeable": True,
        },
        {"baggage_kg": 50},
        "template_id",
        lambda api, world: world.template,
        id="ticket-templates",
    ),
    pytest.param(
        "/api/discounts",
        {
            "name": "Сезонная",
            "discount_type": "percent",
            "discount_value": "10.00",
            "start_date": "2030-05-01T00:00:00Z",
            "end_date": "2030-06-01T00:00:00Z",
        },
        None,  # у скидки нет уникальных столбцов
        {
            "name": "Сезонная",
            "discount_type": "percent",
            "discount_value": "150.00",
            "start_date": "2030-05-01T00:00:00Z",
            "end_date": "2030-06-01T00:00:00Z",
        },
        {"name": "Новая"},
        "discount_id",
        lambda api, world: world.discount,
        id="discounts",
    ),
]


CATALOG_COLUMNS = "url, valid, conflicting, invalid, patch, id_name, referenced"


@pytest.mark.parametrize(CATALOG_COLUMNS, CATALOGS)
def test_record_goes_through_the_whole_cycle(
    api, world, url, valid, conflicting, invalid, patch, id_name, referenced
):
    bad = api.post(url, json=invalid)
    assert bad.status_code == 422
    assert bad.json()["detail"][0]["loc"][0] == "body"

    created = api.post(url, json=valid)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body == {id_name: body[id_name], **valid}
    item = f"{url}/{body[id_name]}"

    if conflicting is not None:
        duplicate = api.post(url, json=conflicting)
        assert (duplicate.status_code, duplicate.json()["code"]) == (409, "already_exists")

    assert api.get(item).json() == body
    assert body[id_name] in [row[id_name] for row in api.get(url).json()]

    changed = api.patch(item, json=patch)
    assert changed.status_code == 200, changed.text
    assert changed.json() == {**body, **patch}
    assert api.patch(item, json={}).json() == changed.json()  # пустой patch ничего не меняет
    assert api.patch(item, json={"unknown": 1}).status_code == 422

    assert api.delete(item).status_code == 204
    assert api.get(item).status_code == 404
    assert api.patch(item, json=patch).status_code == 404
    assert api.delete(item).status_code == 404


@pytest.mark.parametrize("url, referenced", [(c.values[0], c.values[6]) for c in CATALOGS])
def test_record_other_tables_refer_to_cannot_be_deleted(api, world, url, referenced):
    if url == "/api/discounts":  # скидка занята, когда стоит в билете
        response = api.post(
            "/api/bookings", json=booking_payload(world.fare, ["12A"], world.discount)
        )
        assert response.status_code == 201, response.text

    response = api.delete(f"{url}/{referenced(api, world)}")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "in_use"


def test_unused_discount_is_deleted_together_with_its_links(api, world):
    assert api.delete(f"/api/discounts/{world.discount}").status_code == 204
    assert api.get(f"/api/discounts/{world.discount}").status_code == 404
    assert api.get(f"/api/flights/{world.flight}/fares").status_code == 200  # тариф цел


def test_value_the_database_rejects_comes_back_as_422(api, world):
    too_big = api.patch(f"/api/discounts/{world.discount}", json={"discount_value": "150.00"})

    assert too_big.status_code == 422
    assert too_big.json()["code"] == "invalid_value"
