# REST API

Приложение работает от прикладной роли `app_user`: читает всё, а меняет данные
только там, где разрешают права, — бронирования идут через бизнес-функции базы.

- Документация и песочница: `http://127.0.0.1:8000/docs` (Swagger UI).
- Контракт в машиночитаемом виде: `docs/openapi.json`.
- Проверка готовности: `GET /health`.

Страницы веб-интерфейса (`/`, `/search`, `/bookings` и другие) в этот контракт
не входят: OpenAPI описывает только `/api`. Страницы вызывают те же сервисы,
что и роутеры API, поэтому правила в них те же.

Контракт генерируется из кода приложения:

```
uv run python -m app.cli openapi
```

Тест следит, чтобы файл не разошёлся с приложением: после изменения роутеров
или схем его нужно перегенерировать.

## Правило разделения труда

| Кто | Что проверяет |
|---|---|
| Приложение (Pydantic) | синтаксис запроса: типы, обязательность, форматы, неизвестные поля, разрешённые поля сортировки |
| База | значения и состояния: есть ли места, свободно ли место, статус брони, уникальность, ограничения |

Приложение не повторяет правила базы. Оно переводит её отказ в статус HTTP
и машинный код — тот же `SQLSTATE`-код, что возвращает функция.

## Ресурсы

| Метод и адрес | Что делает |
|---|---|
| `GET /api/airports`, `POST`, `GET/PATCH/DELETE /api/airports/{id}` | аэропорты |
| то же для `/api/aircraft` | самолёты |
| то же для `/api/service-classes` | классы обслуживания |
| то же для `/api/ticket-templates` | шаблоны тарифов |
| то же для `/api/discounts` | скидки |
| `GET /api/flights` | расписание: фильтр по маршруту и датам, постранично |
| `GET /api/flights/search` | рейсы на маршрут и дату с тарифами, где хватает мест |
| `POST /api/flights`, `GET/PATCH/DELETE /api/flights/{id}` | рейс |
| `GET /api/flights/{id}/fares`, `POST` | тарифы рейса; новый тариф получает историю цены |
| `GET /api/flights/{id}/seats` | карта мест рейса |
| `GET/PATCH/DELETE /api/fares/{id}` | тариф; смена цены пишется в историю триггером |
| `POST /api/bookings` | забронировать места по тарифу — `201` |
| `GET /api/bookings` | список броней: фильтр, сортировка, страница |
| `GET /api/bookings/{code}` | бронь с пассажирами и платежом |
| `POST /api/bookings/{code}/pay` | оплатить бронь в статусе `pending` |
| `POST /api/bookings/{code}/cancel` | отменить: неоплаченную — отменой, оплаченную — возвратом |
| `GET /api/reports` | список отчётов с параметрами |
| `GET /api/reports/{key}` | выполнить отчёт; параметры — строкой запроса |
| `POST /api/reports/refresh` | пересчитать материализованное представление выручки |

Создание возвращает `201`, удаление — `204` без тела. `PATCH` меняет только
переданные поля; пустой `PATCH` ничего не меняет и возвращает текущее состояние.

Список броней принимает `status`, `payment_status`, `created_from`, `created_to`,
`sort`, `order`, `page`, `limit`. Сортировать можно только по `created_at`,
`total_amount`, `ticket_count`, `status`, `booking_code`: другое значение — `422`.
Ответ списка: `{"items": [...], "total": 709, "page": 1, "limit": 20}`.
Когда фильтр и сортировка — по полям самой брони, страница читается в два шага
(подробности и числа — в `benchmarks/results.md`).

Деньги приходят строками (`"5000.00"`): точность `numeric` не теряется в `float`.

## Отказы

Ошибка проверки запроса — стандартные `422` FastAPI с адресом поля. Здесь в запрос
рейса попало время прилёта раньше времени вылета:

```json
{
  "detail": [
    {
      "type": "value_error",
      "loc": ["body"],
      "msg": "Value error, Время прилёта должно быть позже времени вылета",
      "input": {
        "flight_number": "SU1500",
        "departure_airport_id": 1,
        "arrival_airport_id": 2,
        "aircraft_id": 1,
        "departure_time": "2030-07-16T08:00:00+00:00",
        "arrival_time": "2030-06-06T10:30:00+00:00"
      },
      "ctx": {"error": {}}
    }
  ]
}
```

Отказ базы — тело `{code, detail}`: код разбирает программа, сообщение читает человек:

```json
{"code": "seats_unavailable", "detail": "В тарифе 1 свободных мест меньше, чем 1"}
```

| HTTP | `code` | Когда |
|---|---|---|
| 404 | `not_found` | нет брони, тарифа, рейса, отчёта |
| 404 | `not_found` | запись справочника не найдена |
| 409 | `seats_unavailable` | в тарифе меньше мест, чем просят (`U0001`) |
| 409 | `seat_taken` | место занято действующим билетом |
| 409 | `booking_not_pending` | бронь уже оплачена или отменена (`U0003`) |
| 409 | `booking_already_cancelled` | бронь уже отменена (`U0004`) |
| 409 | `fare_non_refundable` | возврат по невозвратному тарифу (`U0005`) |
| 409 | `flight_departed` | рейс по броне уже отправился (`U0010`) |
| 409 | `aircraft_busy` | самолёт назначен на пересекающийся рейс |
| 409 | `already_exists` | занято уникальное значение |
| 409 | `in_use` | на запись ссылаются другие таблицы |
| 422 | `discount_not_applicable` | скидка не привязана к тарифу или не действует (`U0002`) |
| 422 | `seat_not_in_cabin` | места нет в компоновке самолёта (`U0008`) |
| 422 | `invalid_value` | значение отклонено ограничением `CHECK` или `NOT NULL` |
| 422 | `related_not_found` | запрос ссылается на несуществующую запись |
| 503 | `busy` | блокировка не получена за `lock_timeout` |

## Отчёты

Каждый отчёт — SQL-файл в `sql/queries/`, параметры проверяются до обращения к базе.

| Ключ | Что показывает | Параметры |
|---|---|---|
| `flight_search` | рейсы и тарифы с остатком мест | `departure_iata`, `arrival_iata`, `date`, `passengers` (1) |
| `underloaded_flights` | рейсы с загрузкой ниже порога | `date_from`, `date_to`, `max_load_percent` (30) |
| `top_routes` | лучшие маршруты каждого месяца | `date_from`, `date_to`, `top` (3) |
| `unpaid_bookings` | брони, которые давно ждут оплаты | `older_than_minutes` (30) |
| `unused_discounts` | действующие скидки, ни разу не применённые | — |
| `price_dynamics` | история цены тарифа с изменениями | `flight_fare_id` |
| `revenue_running_total` | выручка нарастающим итогом по датам вылета | `date_from`, `date_to` |
| `sales_by_route` | продажи по маршрутам и доли в выручке | `date_from`, `date_to` |
| `demand_by_class` | спрос по классам обслуживания | `date_from`, `date_to` |
| `frequent_flyers` | пассажиры с несколькими оплаченными перелётами | `date_from`, `date_to`, `min_flights` (2) |
| `passenger_history` | все билеты пассажира — по паспорту, в порядке вылета | `passport_number` |

В скобках — значение по умолчанию. Ответ отчёта: ключ, название, применённые
параметры и строки.

`top_routes` читает материализованное представление `mv_route_revenue`, поэтому
обновляется только после `POST /api/reports/refresh` (загрузка данных `seed` и `load`
делает это сама). Остальные отчёты считают по текущим данным.

## Пример

Значения в примерах иллюстративные: код брони и время создания при каждом запросе другие.

```bash
curl -s -X POST http://127.0.0.1:8000/api/bookings -H "Content-Type: application/json" -d '{
  "flight_fare_id": 2, "discount_id": 3,
  "passengers": [{"seat": "12A", "first_name": "Иван", "last_name": "Иванов",
                  "passport_number": "1234567890"}]
}'
```

```json
{
  "booking_code": "30E16B",
  "status": "pending",
  "created_at": "2026-12-13T21:43:10.123456Z",
  "tickets": [
    {"ticket_id": 7,
     "passenger": {"first_name": "Иван", "last_name": "Иванов", "passport_number": "1234567890"},
     "seat_number": "12A", "price": "5000.00", "discount_amount": "500.00", "status": "reserved"}
  ],
  "payment": {"amount": "4500.00", "method": null, "status": "pending",
              "paid_at": null, "refunded_at": null, "external_ref": null}
}
```

```bash
curl -s -X POST http://127.0.0.1:8000/api/bookings/30E16B/pay \
  -H "Content-Type: application/json" -d '{"method": "sbp", "external_ref": "op-42"}'
```
