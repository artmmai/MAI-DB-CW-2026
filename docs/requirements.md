# Сверка с техническим заданием

По каждому требованию — как оно выполнено, где лежит и чем проверено.
Имена тестов — файлы в `tests/`, если не сказано другое.

## 2.1. Модель данных

| Требование | Как выполнено | Где смотреть | Чем проверено |
|---|---|---|---|
| Не менее 8 содержательных таблиц | 13 таблиц; журнал аудита служебный и не считается | [erd.md](erd.md) | `test_migrations` |
| Связи 1:1 и M:N | 1:1 — `payments` к `bookings` (`UNIQUE (booking_id)`); M:N — `fare_discounts` между тарифами и скидками | [erd.md](erd.md) | `test_business_operations` |
| 3НФ, обоснованная денормализация | функциональные зависимости по каждой таблице; одна сознательная денормализация — `tickets.flight_id` — защищена составным внешним ключом | [data-model.md](data-model.md), разделы 2–3 | `test_constraints` |
| Типы PostgreSQL, PK, FK, NOT NULL, UNIQUE, CHECK | `timestamptz`, `numeric(12,2)`, `text` с `CHECK` длины, ключи `bigint` с `IDENTITY` | миграции `0001`–`0002` | `test_constraints` |
| Обоснованные ON DELETE и ON UPDATE | таблица решений для каждой ссылки | [data-model.md](data-model.md), раздел 5 | `test_deleting_flight_removes_its_fares_history_and_links`, `test_flight_with_sold_tickets_cannot_be_deleted`, `test_unused_discount_is_deleted_together_with_its_links` |
| Не менее трёх нетривиальных бизнес-ограничений | восемь: место рейса — один действующий билет; самолёт — без пересекающихся рейсов; тариф билета относится к рейсу билета; скидка привязана к тарифу; тариф не перепродаётся; жизненный цикл билета; другие | [data-model.md](data-model.md), раздел 4 | `test_only_one_active_ticket_per_seat`, `test_aircraft_cannot_fly_two_overlapping_flights`, `test_ticket_fare_must_belong_to_ticket_flight`, `test_ticket_discount_must_be_linked_to_fare`, `test_more_passengers_than_seats_left` |
| ER-диаграмма, функциональные зависимости, обоснования | диаграмма и таблицы зависимостей | [erd.md](erd.md), [data-model.md](data-model.md) | — |

## 2.2. Данные и миграции

| Требование | Как выполнено | Где смотреть | Чем проверено |
|---|---|---|---|
| Реалистичные данные: все состояния, пограничные случаи, история | демо-набор: 40 рейсов, около 700 броней, 1100 билетов; есть распроданный тариф, рейс без продаж, отправившиеся рейсы, истёкшая и будущая скидки, история цен | [data.md](data.md) | `test_demo_has_every_state_and_boundary_case`, `test_generated_rows_obey_business_rules` |
| Не менее 1000 записей в операционных таблицах | демо-набор | [data.md](data.md) | `test_demo_has_every_state_and_boundary_case` |
| Отдельный набор не менее 100 000 записей | набор `bench`: 130 406 записей в бронях, билетах и платежах | `scripts/benchmark.py`, [data.md](data.md) | `test_bench_set_is_large_and_scales` |
| Первичное наполнение и пакетная загрузка с валидацией и обработкой ошибок | генератор с seed, `COPY` пакетами по 5000, отказы построчно с причиной и отчётом | `app/seed/`, [data.md](data.md) | `test_loader`, `test_cli`, `test_demo_loads_without_rejects_and_business_functions_work_on_it` |
| Миграция, изменяющая структуру существующей базы с сохранением данных | `0002_lifecycle` перестраивает таблицы с данными | миграция `0002`, `sql/demo/v1_sample_data.sql` | `test_migration_moves_v1_data_to_new_model`, `test_migration_refuses_inconsistent_v1_data_and_stays_on_v1` |

## 3. SQL и аналитика

Одиннадцать запросов в `sql/queries/`, по файлу на отчёт.

| Требование | Как выполнено | Чем проверено |
|---|---|---|
| Не менее 8 содержательных запросов | 11 запросов: поиск рейсов, история пассажира, выручка, недозагруженные рейсы и другие | `test_reports` — у каждого контрольные данные и заранее посчитанный результат |
| Многотабличные JOIN, включая внешние соединения | девять запросов соединяют от двух до шести таблиц; внешние — `LEFT JOIN` в `underloaded_flights` и `unpaid_bookings` | `test_underloaded_flights_filter_groups_by_having`, `test_unpaid_bookings_are_old_and_never_paid` |
| Агрегатные функции, GROUP BY, HAVING | `HAVING` — в `underloaded_flights` и `frequent_flyers` | `test_underloaded_flights_filter_groups_by_having`, `test_frequent_flyers_have_enough_paid_flights` |
| EXISTS / NOT EXISTS | `NOT EXISTS` в `unpaid_bookings` и `unused_discounts` | `test_unpaid_bookings_are_old_and_never_paid`, `test_unused_discounts_are_active_linked_and_never_applied` |
| CTE, включая многоэтапные вычисления | `sales_by_route` и `demand_by_class` — три этапа в `WITH` | `test_sales_by_route_shares_the_revenue`, `test_demand_by_class` |
| Оконные функции | `ROW_NUMBER` в `top_routes`, `LAG` в `price_dynamics`, `SUM OVER` в `revenue_running_total` | `test_top_routes_rank_routes_inside_each_month`, `test_price_dynamics_compares_each_price_with_the_previous`, `test_revenue_running_total_by_departure_date` |
| Не менее двух комплексных отчётов с несколькими этапами | `sales_by_route`, `demand_by_class` | те же тесты |
| Не менее двух VIEW | `v_flight_occupancy`, `v_booking_summary`, `v_flight_seat_map` | `test_seat_map_lists_the_cabin_and_its_occupancy`, `test_business_operations` |
| MATERIALIZED VIEW с обновлением | `mv_route_revenue`, функция `refresh_analytics()` | `test_top_routes_follow_the_refresh_of_the_materialized_view`, `test_app_role_refreshes_analytics` |

## 4. Серверная логика и целостность

| Требование | Как выполнено | Где смотреть | Чем проверено |
|---|---|---|---|
| Не менее двух функций или процедур | `book_flight`, `pay_booking`, `cancel_booking`, `refresh_analytics` | миграция `0003`, [data-model.md](data-model.md), раздел 6 | `test_business_operations` |
| Не менее двух триггеров | пять: история цены, аудит трёх таблиц, защита билета | [data-model.md](data-model.md), раздел 6 | `test_triggers` |
| Аудит минимум двух сущностей: тип операции, время, изменённые данные | журнал `bookings`, `tickets`, `payments`: операция, время, изменившиеся столбцы со старым и новым значением | [data-model.md](data-model.md), раздел 6 | `test_audit_logs_operations_with_changed_columns`, `test_audit_logs_deletes`, `test_booking_history_collects_the_audit_log_of_one_booking` |
| Исключительные ситуации с сохранением согласованности | функции сообщают об отказе собственными кодами SQLSTATE, транзакция откатывается целиком; коды — в таблице | [data-model.md](data-model.md), раздел 8 | `test_booking_refusals_come_from_the_database_with_a_code`, `test_failure_on_the_last_step_leaves_no_trace` |
| Распределение логики между приложением и СУБД обосновано | база проверяет значения и состояния, приложение — синтаксис запроса | [data-model.md](data-model.md), раздел 6 | — |

## 5. Транзакции и конкурентный доступ

| Требование | Как выполнено | Где смотреть | Чем проверено |
|---|---|---|---|
| Не менее двух составных операций, атомарно меняющих несколько таблиц | бронирование меняет до пяти таблиц (тариф, бронь, платёж, билеты, пассажиры), оплата — три, отмена — четыре | [transactions.md](transactions.md), раздел 1 | `test_business_operations` |
| Успешное выполнение и полный откат при ошибке | отказ на последнем шаге `book_flight` стирает и все предыдущие | [transactions.md](transactions.md), раздел 2 | `test_failure_on_the_last_step_leaves_no_trace` |
| Одна операция из двух независимых подключений | две транзакции на двух подключениях, моменты старта заданы событиями | [transactions.md](transactions.md), разделы 4–7 | `test_race_for_last_seat_has_exactly_one_winner`, `test_waiting_transaction_acts_on_the_outcome_of_the_first` |
| Аномалия конкурентного доступа и её предотвращение | потерянное обновление при последнем месте тарифа, два билета на одном месте, взаимоблокировка — у каждой своя защита | [transactions.md](transactions.md), разделы 4–6 | `test_race_for_one_seat_across_fares_keeps_one_ticket`, `test_reversed_seat_order_never_deadlocks` |
| Конфликт транзакций и обработка ошибки | конфликт завершается понятным отказом, а не зависанием или порчей данных | [transactions.md](transactions.md), разделы 7–8 | `test_concurrent_payments_take_money_once`, `test_concurrent_cancellations_return_seats_once`, `test_payment_and_cancellation_run_one_after_another` |
| Демонстрация | `scripts/demo_concurrency.py`: три гонки, в каждой небезопасный вариант и рабочий | [transactions.md](transactions.md), раздел 9 | `test_demo_reproduces_every_race` |

## 6. Оптимизация и производительность

| Требование | Как выполнено | Где смотреть |
|---|---|---|
| Не менее трёх запросов, характерных для нагрузки | замерены шесть: поиск рейсов, история пассажира, выручка за период, история изменений брони и страница списка броней — в двух вариантах запроса | [benchmarks/results.md](../benchmarks/results.md) |
| EXPLAIN (ANALYZE, BUFFERS), затраты, возможности оптимизации | планы всех операторов каждого запроса с числом прочитанных страниц | там же |
| Обоснование индексов и их влияние на планы и время | два индекса с разбором планов до и после | там же |
| Сравнительная таблица | время под нагрузкой, время и страницы по планам | там же |
| Влияние индексов на изменение данных | вставка и обновление дорожают примерно на 10 % | там же |
| Отсутствие ускорения объяснено | у трёх запросов индексы ничего не меняют — объяснено по планам | там же |

Скрипт замеров проверен тестами на структуру вывода: `test_benchmark`.

## 7. Прикладное приложение

| Требование | Как выполнено | Где смотреть | Чем проверено |
|---|---|---|---|
| CRUD основных сущностей с проверкой входных данных | создание, чтение, изменение и удаление справочников, рейсов и тарифов; брони, билеты и платежи меняются только бизнес-операциями | [api.md](api.md) | `test_api_catalogs`, `test_api_flights`, `test_api_bookings` |
| Не менее трёх пользовательских сценариев из нескольких шагов | бронь → оплата → отмена с возвратом; смена цены → история цены → предложение в поиске; отчёт по параметрам → пересчёт аналитики; загрузка с отказами | [README](../README.md), раздел «Сценарий демонстрации» | `test_web`, `test_cli` |
| Аналитические запросы и отчёты | 11 отчётов в API и на странице «Отчёты» | [api.md](api.md) | `test_reports`, `test_reports_run_with_form_parameters` |
| Обработка ошибок СУБД | отказ базы переводится в статус HTTP и код; тело `{code, detail}` | [api.md](api.md), раздел «Отказы» | `test_booking_refusals_come_from_the_database_with_a_code`, `test_value_the_database_rejects_comes_back_as_422`, `test_flight_conflicts_with_existing_data` |
| Фильтрация, сортировка, пагинация | список броней и расписание | [api.md](api.md) | `test_booking_list_filters_sorts_and_pages`, `test_schedule_filters_by_route_and_dates`, `test_bookings_list_filters_sorts_and_pages` |
| Документация OpenAPI или эквивалент | Swagger на `/docs`, контракт в `docs/openapi.json` | [api.md](api.md) | `test_openapi` |
| Отдельное подключение с минимальными привилегиями | роль `app_user`: чтение всего, изменение только разрешённого, операции — через функции | [data-model.md](data-model.md), раздел 7 | `test_privileges` |
| Пароли не в исходном коде | пароли в `.env`, файл вне git и образа | `app/settings.py`, `.env.example` | — |

Про CRUD броней. У броней, билетов и платежей нет удаления и произвольного изменения —
это финансовые документы с историей. Их жизненный цикл задают три операции:
бронирование, оплата, отмена. Прикладная роль не может обойти их: у неё нет прав
менять эти таблицы напрямую, что и проверяет `test_privileges`.

## 8. Тестирование и развёртывание

| Требование | Чем проверено |
|---|---|
| Ограничения целостности и некорректные операции | `test_constraints`, `test_triggers`, `test_privileges`, `test_invalid_booking_request_is_rejected_before_the_database` |
| CRUD и бизнес-операции | `test_api_catalogs`, `test_api_flights`, `test_api_bookings`, `test_business_operations` |
| Атомарность транзакций и откат при ошибках | `test_concurrency`, `test_failure_on_the_last_step_leaves_no_trace`, `test_migration_refuses_inconsistent_v1_data_and_stays_on_v1` |
| Не менее трёх аналитических запросов на контрольных данных | все 11 отчётов на рукописных данных из `tests/ledger.py` с заранее посчитанным результатом — `test_reports` |
| Развёртывание через Docker Compose | `docker-compose.yml`: PostgreSQL и приложение, запуск одной командой — [README](../README.md) |

Всего 193 теста; распределение по группам — в [README](../README.md).

## 9. Состав материалов

| Материал | Где |
|---|---|
| Репозиторий с кодом, SQL-скриптами и миграциями | этот репозиторий |
| ER-диаграмма и краткое описание предметной области | [erd.md](erd.md), [data-model.md](data-model.md), раздел 1 |
| Скрипты создания, наполнения и тестовой базы | создание — `alembic/versions/`; наполнение — `app/seed/`, `app/cli.py`, `sql/demo/`; тестовая база — `tests/conftest.py`, `tests/dbkit.py`, `tests/builders.py`, `tests/ledger.py` |
| README с запуском и демонстрацией | [README](../README.md) |
| Описание вклада каждого участника | [contributions.md](contributions.md) — заполняет команда |
