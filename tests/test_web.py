"""Веб-интерфейс: страницы и формы работают через те же сервисы, что и REST API.

Сценарии здесь сквозные: поиск → бронь → оплата, отмена → возврат,
смена цены → история. Каждое действие формы отвечает перенаправлением.
"""

import html
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from builders import booking_payload, flight_payload
from ledger import build_ledger

ROUTE = {"departure_iata": "SVO", "arrival_iata": "LED", "date": "2030-06-01"}
PERIOD = {"date_from": "2030-06-01", "date_to": "2030-07-31"}
PERSON = {"first_name": "Иван", "last_name": "Иванов", "passport_number": "1234567890"}
ANOTHER = {"first_name": "Борис", "last_name": "Петров", "passport_number": "1234567891"}
FIELDS = ("seat", "first_name", "last_name", "passport_number")


def booking_form(*passengers: dict, fare: int, discount: int | None = None) -> dict:
    """Данные формы бронирования: поля пассажира повторяются в каждой строке таблицы."""
    data = {"flight_fare_id": str(fare)}
    for name in FIELDS:
        data[name] = [passenger[name] for passenger in passengers]
    if discount is not None:
        data["discount_id"] = str(discount)
    return data


def location(response) -> str:
    """Путь перенаправления: адрес в заголовке Location абсолютный."""
    return urlsplit(response.headers["location"]).path


def post_actions(page: str) -> list[str]:
    """Адреса, на которые браузер действительно отправит формы."""
    return [
        urlsplit(html.unescape(action)).path
        for action in re.findall(r'<form method="post" action="([^"]+)"', page)
    ]


def book(api, fare: int, *passengers: dict, discount: int | None = None) -> str:
    """Бронирует через форму и возвращает адрес карточки брони."""
    form = api.get("/book", params={"flight_fare_id": fare, "passengers": len(passengers)})
    [action] = post_actions(form.text)
    assert action == "/book"
    response = api.post(
        action,
        data=booking_form(*passengers, fare=fare, discount=discount),
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return location(response)


def codes_on(page: str) -> list[str]:
    """Адреса карточек, на которые ссылается список броней, в порядке на странице.
    Адреса в шаблоне абсолютные, поэтому сравнивается путь."""
    return re.findall(r'href="(?:https?://[^/]+)?(/bookings/[A-Z0-9]{6})"', page)


def test_search_offers_fares_and_leads_to_the_booking_form(api, world):
    home = api.get("/")

    assert home.status_code == 200
    assert 'name="date"' in home.text and "Москва (SVO)" in home.text
    assert "Забронировать" not in home.text  # на главной — только форма
    assert home.text.count("Выберите аэропорт") == 2  # «любого аэропорта» в поиске нет

    found = api.get("/search", params=ROUTE)
    assert found.status_code == 200
    assert f"flight_fare_id={world.fare}&passengers=1" in found.text
    assert f"flight_fare_id={world.refundable_fare}&passengers=1" in found.text

    empty = api.get("/search", params=ROUTE | {"date": "2030-06-02"})
    assert "рейсов нет" in empty.text
    assert "/flights?departure_iata=SVO&amp;arrival_iata=LED" in empty.text  # выход в расписание

    wrong = api.get("/search", params=ROUTE | {"passengers": "20"})
    assert wrong.status_code == 422
    assert "Проверьте поля поиска" in wrong.text


def test_booking_form_lists_free_seats_and_linked_discounts(api, world):
    assert api.post("/api/bookings", json=booking_payload(world.fare, ["12A"])).status_code == 201

    form = api.get("/book", params={"flight_fare_id": world.fare, "passengers": 2})
    assert form.status_code == 200
    assert form.text.count('<select name="seat">') == 2
    assert 'value="12B"' in form.text
    assert 'value="12A"' not in form.text  # занятые места в списке нет
    assert "Ранняя покупка" in form.text  # скидка привязана к базовому тарифу

    other = api.get("/book", params={"flight_fare_id": world.refundable_fare})
    assert "Ранняя покупка" not in other.text  # к гибкому она не привязана

    missing = api.get("/book", params={"flight_fare_id": 999999})
    assert (missing.status_code, "Тариф не найден" in missing.text) == (404, True)

    wrong = api.get("/book", params={"flight_fare_id": world.fare, "passengers": 0})
    assert (wrong.status_code, "Проверьте параметры формы" in wrong.text) == (422, True)


def test_search_explains_why_there_are_no_offers(api, world):
    for fare_id in (world.fare, world.refundable_fare):
        api.post(f"/fares/{fare_id}", data={"available_seats": "0"})

    sold_out = api.get("/search", params=ROUTE)
    assert "не хватает мест" in sold_out.text
    assert "/book?flight_fare_id=" not in sold_out.text

    gone = api.post(
        "/api/flights",
        json=flight_payload(
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            datetime(2026, 1, 5, tzinfo=UTC),
        ),
    )
    assert gone.status_code == 201
    departed = api.get("/search", params=ROUTE | {"date": "2026-01-05"})
    assert "уже отправились" in departed.text


def test_flight_card_leads_to_booking_by_fares_that_have_seats(api, world):
    card = api.get(f"/flights/{world.flight}").text
    assert f'/book?flight_fare_id={world.fare}"' in card
    assert f'/book?flight_fare_id={world.refundable_fare}"' in card
    assert "Сохранить" not in card and "История цены" not in card
    assert 'class="cta"' in card and "Возвратный" in card
    assert "распродан" not in card

    api.post(f"/fares/{world.fare}", data={"available_seats": "0"})
    card = api.get(f"/flights/{world.flight}").text
    assert f'/book?flight_fare_id={world.fare}"' not in card
    assert card.count("распродан") == 1


def test_flight_that_already_departed_offers_no_booking(api, world):
    gone = api.post(
        "/api/flights",
        json=flight_payload(
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            datetime(2026, 1, 5, tzinfo=UTC),
        ),
    )
    made = api.post(
        f"/api/flights/{gone.json()['flight_id']}/fares",
        json={"template_id": world.template, "price": "5000.00", "available_seats": 10},
    )
    assert (gone.status_code, made.status_code) == (201, 201)

    card = api.get(f"/flights/{gone.json()['flight_id']}").text
    assert "Рейс уже вылетел" in card
    assert "Забронировать" not in card  # места есть, но рейс ушёл


def test_search_book_pay_scenario(api, world):
    card = book(api, world.fare, {"seat": "12A", **PERSON}, {"seat": "12B", **ANOTHER})

    assert card.startswith("/bookings/")
    shown = api.get(card)
    assert shown.status_code == 200
    assert "создана. Она ждёт оплаты." in shown.text
    assert "Иванов Иван" in shown.text and "Петров Борис" in shown.text
    assert "10 000 ₽" in shown.text  # сумма платежа: два места по 5 000
    assert "зарезервировано" in shown.text and shown.text.count('name="method"') == 1
    assert "создана" not in api.get(card).text  # сообщение показывается один раз

    paid = api.post(
        f"{card}/pay", data={"method": "sbp", "external_ref": "op-42"}, follow_redirects=False
    )
    assert (paid.status_code, location(paid)) == (303, card)

    shown = api.get(card).text
    assert "Оплата прошла" in shown
    assert "выдано" in shown and "оплачено" in shown and "СБП" in shown
    assert 'name="method"' not in shown  # оплаченное не оплачивают второй раз
    assert "изменение" in shown and "создание" in shown  # журнал изменений
    assert api.get("/api/bookings").json()["total"] == 1


def test_booking_with_discount_applies_it(api, world):
    card = book(api, world.fare, {"seat": "12A", **PERSON}, discount=world.discount)
    shown = api.get(card).text

    assert "500 ₽" in shown  # скидка 10 % выбрана в форме
    assert api.get("/api/bookings").json()["items"][0]["total_amount"] == "4500.00"


def test_invalid_booking_form_is_shown_again_with_explanations(api, world):
    short = booking_form({**PERSON, "seat": "3A", "passport_number": "123456"}, fare=world.fare)
    refused_passport = api.post("/book", data=short)
    assert refused_passport.status_code == 422
    assert "Введите серию и номер паспорта без пробелов — 10 цифр" in refused_passport.text
    assert post_actions(refused_passport.text) == ["/book"]
    assert 'value="123456"' in refused_passport.text

    bad_seat = api.post("/book", data=booking_form({"seat": "01A", **PERSON}, fare=world.fare))
    assert bad_seat.status_code == 422
    assert "Проверьте поля формы" in bad_seat.text
    assert "Недопустимое значение" in bad_seat.text
    assert 'value="Иванов"' in bad_seat.text  # введённое сохраняется

    nobody = api.post("/book", data={"flight_fare_id": world.fare})
    assert nobody.status_code == 422
    assert api.get("/api/bookings").json()["total"] == 0

    # Запрос не из браузера: у второго пассажира нет половины полей — это ошибка формы
    lopsided = api.post(
        "/book",
        data={
            "flight_fare_id": world.fare,
            "seat": ["12A", "12B"],
            "first_name": "Иван",
            "last_name": "Иванов",
            "passport_number": "1234567890",
        },
    )
    assert lopsided.status_code == 422

    # Отказ базы — тем же текстом, что и в API, и с тем же статусом
    taken = api.post("/api/bookings", json=booking_payload(world.fare, ["12A"]))
    assert taken.status_code == 201
    refusal = api.post("/api/bookings", json=booking_payload(world.fare, ["12A"])).json()
    refused = api.post("/book", data=booking_form({"seat": "12A", **PERSON}, fare=world.fare))
    assert refused.status_code == 409
    assert html.escape(refusal["detail"]) in refused.text
    assert api.get("/api/bookings").json()["total"] == 1


def test_paid_refundable_booking_is_refunded_on_cancel(api, world):
    card = book(api, world.refundable_fare, {"seat": "1A", **PERSON})
    pay, cancel = post_actions(api.get(card).text)
    assert (pay, cancel) == (f"{card}/pay", f"{card}/cancel")
    paid = api.post(pay, data={"method": "card"})
    assert post_actions(paid.text) == [cancel]

    cancelled = api.post(cancel, follow_redirects=False)
    assert (cancelled.status_code, location(cancelled)) == (303, card)

    shown = api.get(card).text
    assert "деньги возвращены" in shown
    assert "возвращено" in shown and "отменено" in shown
    assert "Отменить бронь" not in shown  # отменённое не отменяют второй раз


def test_cancel_of_paid_non_refundable_booking_is_refused(api, world):
    card = book(api, world.fare, {"seat": "12A", **PERSON})
    api.post(f"{card}/pay", data={"method": "card"})

    refused = api.post(f"{card}/cancel")

    assert refused.status_code == 409
    assert "оплачено" in refused.text  # бронь осталась оплаченной


def test_price_change_is_written_to_history(api, world):
    page = api.get(f"/manager/flights/{world.flight}")
    assert page.status_code == 200
    assert 'value="5000.00"' in page.text
    assert "Забронировать" not in page.text and "Покупатель" in page.text
    assert page.text.count('class="seat') == 180

    saved = api.post(f"/fares/{world.fare}", data={"price": "5500"}, follow_redirects=False)
    assert (saved.status_code, location(saved)) == (303, f"/manager/flights/{world.flight}")

    page = api.get(f"/manager/flights/{world.flight}").text
    assert "Тариф «Базовый» изменён: цена 5 500 ₽." in page
    assert 'value="5500.00"' in page
    assert "5 000 ₽" in page and "5 500 ₽" in page and "10.00 %" in page  # история цены

    restocked = api.post(
        f"/fares/{world.fare}", data={"available_seats": "40"}, follow_redirects=False
    )
    assert (restocked.status_code, location(restocked)) == (303, f"/manager/flights/{world.flight}")

    page = api.get(f"/manager/flights/{world.flight}").text
    assert "Тариф «Базовый» изменён: запас мест 40." in page
    assert 'value="5500.00"' in page  # цена не менялась

    negative = api.post(f"/fares/{world.fare}", data={"price": "-1"})
    assert (negative.status_code, "Недопустимое значение" in negative.text) == (422, True)
    empty = api.post(f"/fares/{world.fare}", data={})
    assert (empty.status_code, "Укажите новую цену или запас мест" in empty.text) == (422, True)
    assert api.post("/fares/999999", data={"price": "1"}).status_code == 404


def test_bookings_list_filters_sorts_and_pages(api, world):
    first = book(api, world.fare, {"seat": "12A", **PERSON})
    second = book(api, world.fare, {"seat": "12B", **ANOTHER})
    third = book(api, world.refundable_fare, {"seat": "1A", **PERSON})

    waiting = api.get("/bookings", params={"status": "pending", "limit": 2})
    assert waiting.status_code == 200
    assert codes_on(waiting.text) == [third, second]  # сначала новые
    assert "Страница 1 из 2" in waiting.text
    assert "limit=2&amp;page=2" in waiting.text  # фильтр переходит в ссылку страницы
    assert "sort=total_amount&amp;order=asc" in waiting.text
    rest = api.get("/bookings", params={"status": "pending", "limit": 2, "page": 2})
    assert codes_on(rest.text) == [first]

    api.post(f"{third}/pay", data={"method": "card"})
    assert codes_on(api.get("/bookings", params={"status": "paid"}).text) == [third]
    assert codes_on(api.get("/bookings", params={"status": "pending"}).text) == [second, first]

    wrong = api.get("/bookings", params={"sort": "nope"})
    assert (wrong.status_code, "Проверьте параметры списка" in wrong.text) == (422, True)


def test_schedule_and_catalogs_are_read_only_pages(api, world):
    schedule = api.get("/flights", params={"departure_iata": "SVO"})
    assert f'/flights/{world.flight}"' in schedule.text
    assert "Выбрать тариф" in schedule.text and "Есть места" in schedule.text
    assert api.get("/flights/999999").status_code == 404

    catalogs = api.get("/catalogs")
    assert "Аэропорты" in catalogs.text and "Аэропорт SVO" in catalogs.text
    assert "Шаблоны тарифов" in catalogs.text and "Гибкий" in catalogs.text
    assert 'method="post"' not in catalogs.text

    assert api.get("/static/style.css").status_code == 200


def test_reports_run_with_form_parameters(api, mig_engine, app_engine):
    build_ledger(mig_engine, app_engine)

    listed = api.get("/reports")
    assert listed.status_code == 200
    assert "/reports/top_routes" in listed.text
    assert "Топ маршрутов по месяцам" in listed.text

    revenue = api.get("/reports/revenue_running_total", params=PERIOD)
    assert revenue.status_code == 200
    assert "95 000 ₽" in revenue.text  # нарастающий итог за июнь и июль
    assert "С даты: 2030-06-01" in revenue.text

    reversed_period = {"date_from": "2030-07-01", "date_to": "2030-06-01"}
    wrong = api.get("/reports/top_routes", params=reversed_period)
    assert wrong.status_code == 422
    assert "Проверьте параметры отчёта «Топ маршрутов по месяцам»" in wrong.text
    assert api.get("/reports/no_such_report").status_code == 404

    [refresh] = post_actions(listed.text)
    assert refresh == "/reports/refresh"
    refreshed = api.post(refresh, follow_redirects=False)
    assert (refreshed.status_code, location(refreshed)) == (303, "/reports")
    assert "Аналитика пересчитана" in api.get("/reports").text


def test_unknown_pages_report_not_found(api):
    missing = api.get("/bookings/NOCODE")
    assert (missing.status_code, "Бронь с таким кодом не найдена" in missing.text) == (404, True)
    assert api.get("/nowhere").status_code == 404


def test_periods_filter_before_pagination_and_keep_route(api, world):
    past = []
    for day in (1, 3):
        made = api.post(
            "/api/flights",
            json=flight_payload(
                world.aircraft,
                world.departure_airport,
                world.arrival_airport,
                datetime(2025, 1, day, tzinfo=UTC),
            ),
        )
        assert made.status_code == 201
        past.append(f'/flights/{made.json()["flight_id"]}"')

    future = f'/flights/{world.flight}"'
    upcoming = api.get("/flights?limit=1").text
    assert future in upcoming and past[0] not in upcoming
    first = api.get("/flights?period=past&departure_iata=SVO&limit=1").text
    assert past[1] in first and past[0] not in first and future not in first
    assert "Рейс уже вылетел" in first
    next_page = html.unescape(re.search(r'href="([^"]+)">Вперёд', first)[1])
    assert "period=past" in next_page and "departure_iata=SVO" in next_page
    assert past[0] in api.get(next_page).text
    combined = api.get("/flights?period=all").text
    assert future in combined and all(link in combined for link in past)
    assert api.get("/flights?period=bad").status_code == 422
    assert "Рейсов с такими условиями нет" in api.get("/flights?date_to=2025-01-05").text
    manager = api.get("/manager")
    assert manager.url.path == "/manager/flights"
    assert all("/manager" + link in manager.text for link in [future, *past])


def test_schedule_distinguishes_sold_out_and_missing_fares(api, world):
    for fare_id in (world.fare, world.refundable_fare):
        api.post(f"/fares/{fare_id}", data={"available_seats": "0"})
    made = api.post(
        "/api/flights",
        json=flight_payload(
            world.aircraft,
            world.departure_airport,
            world.arrival_airport,
            datetime(2030, 7, 5, tzinfo=UTC),
        ),
    )
    assert made.status_code == 201
    schedule = api.get("/flights").text
    assert "Распродан" in schedule and "Нет доступных тарифов" in schedule
    assert "Выбрать тариф" not in schedule
    empty = api.get(f"/flights/{made.json()['flight_id']}").text
    assert "Нет доступных тарифов" in empty and "Забронировать" not in empty
    full = api.get(f"/flights/{world.flight}").text
    assert "Все билеты распроданы" in full and "Забронировать" not in full
