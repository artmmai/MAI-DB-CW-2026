# ER-диаграмма

## 1. Исходная схема

Исходная схема разработана в лабораторных работах № 1–2.
Типы показаны как на диаграмме: `int2`, `varchar`, `numeric`, `timestamp`.

| Таблица | Столбцы |
|---|---|
| `airports` | `airport_id` PK, `name`, `city`, `iata_code` |
| `aircraft` | `aircraft_id` PK, `model`, `registration_number`, `capacity` |
| `service_classes` | `service_class_id` PK, `name`, `description` |
| `ticket_templates` | `template_id` PK, `service_class_id` FK, `template_name`, `baggage_kg`, `refundable`, `changeable` |
| `discounts` | `discount_id` PK, `name`, `discount_type`, `discount_value`, `start_date`, `end_date` |
| `flights` | `flight_id` PK, `flight_number`, `departure_airport_id` FK, `arrival_airport_id` FK, `aircraft_id` FK, `departure_time`, `arrival_time` |
| `flight_fares` | `flight_fare_id` PK, `flight_id` FK, `template_id` FK, `price`, `available_seats` |
| `fare_discounts` | `flight_fare_id` PK, FK; `discount_id` PK, FK |
| `price_history` | `price_history_id` PK, `flight_fare_id` FK, `price`, `changed_at` |
| `passengers` | `passenger_id` PK, `first_name`, `last_name`, `passport_number` |
| `bookings` | `booking_id` PK, `booking_code`, `created_at`, `status` |
| `tickets` | `ticket_id` PK, `booking_id` FK, `passenger_id` FK, `flight_id` FK, `fare_fare_id` FK, `seat_number`, `price`, `discount_id` FK, `discount_amount` |

Связи исходной схемы — все 1:M, плюс одна M:N:

| Родитель | Потомок | Кратность |
|---|---|---|
| `airports` | `flights` | 1:M по аэропорту вылета и отдельно по аэропорту прилёта |
| `aircraft` | `flights` | 1:M |
| `flights` | `flight_fares` | 1:M |
| `service_classes` | `ticket_templates` | 1:M |
| `ticket_templates` | `flight_fares` | 1:M |
| `flights` | `tickets` | 1:M |
| `flight_fares` | `tickets` | 1:M |
| `flight_fares` | `price_history` | 1:M |
| `bookings` | `tickets` | 1:M |
| `passengers` | `tickets` | 1:M |
| `discounts` | `tickets` | 1:M |
| `flight_fares` и `discounts` | `fare_discounts` | M:N |

## 2. Что изменилось и почему

| В исходной схеме | В проекте | Причина |
|---|---|---|
| Все ключи и счётчики — `int2` | ключи `bigint GENERATED ALWAYS AS IDENTITY`, счётчики `integer` | `smallint` вмещает максимум 32 767, а ТЗ требует набор от 100 000 записей |
| Нет связи 1:1 | `payments`, `UNIQUE (booking_id)` | Один платёж на бронь в принятой модели, ограничение UNIQUE исключает повторные платежи |
| У билета нет статуса | `tickets.status` | без статуса не моделируются оплата, возврат и освобождение места |
| `timestamp`, `varchar` | `timestamptz`, `text` с `CHECK` длины, `numeric(12,2)` для денег | временные зоны, ограничения длины строк и точное хранение денежных сумм |
| `tickets.fare_fare_id` | `flight_fare_id` | опечатка на диаграмме |
| `bookings.status` без ограничений | `CHECK (status IN ('pending','paid','cancelled'))` | жизненный цикл брони |
| Нет ключей на справочниках | `UNIQUE` по естественным ключам | `iata_code`, `registration_number`, `passport_number`, `booking_code`, `(flight_number, departure_time)` и др. |
| — | `audit_log` | журнал изменений строк; служебная таблица, в число содержательных не входит |

Базовая схема по ERD создаётся миграцией `0001`, жизненный цикл добавляет `0002`,
серверную логику — `0003`, индексы для отчётов и списка броней — `0004`.

## 3. Итоговая схема

13 содержательных таблиц и служебный журнал аудита.

```mermaid
erDiagram
    service_classes ||--o{ ticket_templates : "класс обслуживания"
    ticket_templates ||--o{ flight_fares : "шаблон тарифа"
    airports ||--o{ flights : "аэропорт вылета"
    airports ||--o{ flights : "аэропорт прилёта"
    aircraft ||--o{ flights : "самолёт"
    flights ||--o{ flight_fares : "тарифы рейса"
    flight_fares ||--o{ fare_discounts : ""
    discounts ||--o{ fare_discounts : ""
    flight_fares ||--o{ price_history : "история цены"
    bookings ||--|| payments : "платёж"
    bookings ||--o{ tickets : ""
    passengers ||--o{ tickets : ""
    flights ||--o{ tickets : ""
    flight_fares ||--o{ tickets : ""

    airports {
        bigint airport_id PK
        text name
        text city
        text iata_code UK
    }
    aircraft {
        bigint aircraft_id PK
        text model
        text registration_number UK
        integer capacity
    }
    service_classes {
        bigint service_class_id PK
        text name UK
        text description
    }
    ticket_templates {
        bigint template_id PK
        bigint service_class_id FK
        text template_name
        integer baggage_kg
        boolean refundable
        boolean changeable
    }
    discounts {
        bigint discount_id PK
        text name
        text discount_type
        numeric discount_value
        timestamptz start_date
        timestamptz end_date
    }
    flights {
        bigint flight_id PK
        text flight_number
        bigint departure_airport_id FK
        bigint arrival_airport_id FK
        bigint aircraft_id FK
        timestamptz departure_time
        timestamptz arrival_time
    }
    flight_fares {
        bigint flight_fare_id PK
        bigint flight_id FK
        bigint template_id FK
        numeric price
        integer available_seats
    }
    fare_discounts {
        bigint flight_fare_id PK
        bigint discount_id PK
    }
    price_history {
        bigint price_history_id PK
        bigint flight_fare_id FK
        numeric price
        timestamptz changed_at
    }
    passengers {
        bigint passenger_id PK
        text first_name
        text last_name
        text passport_number UK
    }
    bookings {
        bigint booking_id PK
        text booking_code UK
        timestamptz created_at
        text status
    }
    payments {
        bigint payment_id PK
        bigint booking_id FK "UNIQUE: связь 1:1"
        numeric amount
        text method
        text status
        timestamptz created_at
        timestamptz paid_at
        timestamptz refunded_at
        text external_ref
    }
    tickets {
        bigint ticket_id PK
        bigint booking_id FK
        bigint passenger_id FK
        bigint flight_id FK
        bigint flight_fare_id FK
        text seat_number
        numeric price
        bigint discount_id "FK вместе с flight_fare_id"
        numeric discount_amount
        text status
    }
    audit_log {
        bigint audit_id PK
        text table_name
        text operation
        bigint row_pk
        timestamptz changed_at
        jsonb changed_data
    }
```

На диаграмме не показаны две вещи, которые видны только в SQL:

- **Составные внешние ключи `tickets`:** `(flight_fare_id, flight_id) → flight_fares` и
  `(flight_fare_id, discount_id) → fare_discounts`.
- **Частичный уникальный индекс `tickets_active_seat_uq`:** `(flight_id, seat_number)`
  среди билетов в статусах `reserved` и `issued`.

Полный текст схемы — в миграциях `alembic/versions/`, обоснование решений — в
[data-model.md](data-model.md).
