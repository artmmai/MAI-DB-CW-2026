"""initial schema: таблицы ERD, ограничения, аудит и история цены

Revision ID: 0001
Revises:
Create Date: 2026-12-13

Схема версии 1 — по ERD предметной области. Типы данных приведены к требованиям
проекта: идентификаторы bigint вместо smallint, время timestamptz вместо timestamp.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        -- Расширение нужно для exclusion-ограничения на рейсах:
        -- обычный столбец bigint попадает в GiST-индекс только через btree_gist.
        CREATE EXTENSION IF NOT EXISTS btree_gist;

        -- ===== 1. Справочники =====

        CREATE TABLE airports (
            airport_id bigint GENERATED ALWAYS AS IDENTITY,
            name       text NOT NULL,
            city       text NOT NULL,
            iata_code  text NOT NULL,
            CONSTRAINT airports_pk PRIMARY KEY (airport_id),
            CONSTRAINT airports_name_len_ck CHECK (char_length(name) BETWEEN 1 AND 120),
            CONSTRAINT airports_city_len_ck CHECK (char_length(city) BETWEEN 1 AND 80),
            CONSTRAINT airports_iata_code_format_ck CHECK (iata_code ~ '^[A-Z]{3}$'),
            CONSTRAINT airports_iata_code_uq UNIQUE (iata_code)
        );
        COMMENT ON TABLE airports IS 'Аэропорты. iata_code — трёхбуквенный код ИАТА.';

        CREATE TABLE aircraft (
            aircraft_id         bigint GENERATED ALWAYS AS IDENTITY,
            model               text NOT NULL,
            registration_number text NOT NULL,
            capacity            integer NOT NULL,
            CONSTRAINT aircraft_pk PRIMARY KEY (aircraft_id),
            CONSTRAINT aircraft_model_len_ck CHECK (char_length(model) BETWEEN 1 AND 80),
            CONSTRAINT aircraft_registration_number_format_ck
                CHECK (registration_number ~ '^[A-Z0-9-]{2,20}$'),
            CONSTRAINT aircraft_capacity_ck CHECK (capacity > 0),
            CONSTRAINT aircraft_registration_number_uq UNIQUE (registration_number)
        );
        COMMENT ON TABLE aircraft IS
            'Самолёты. capacity задаёт компоновку кабин: 6 кресел в ряду, буквы A–F.';

        CREATE TABLE service_classes (
            service_class_id bigint GENERATED ALWAYS AS IDENTITY,
            name             text NOT NULL,
            description      text NOT NULL,
            CONSTRAINT service_classes_pk PRIMARY KEY (service_class_id),
            CONSTRAINT service_classes_name_len_ck CHECK (char_length(name) BETWEEN 1 AND 40),
            CONSTRAINT service_classes_description_len_ck CHECK (char_length(description) <= 500),
            CONSTRAINT service_classes_name_uq UNIQUE (name)
        );

        CREATE TABLE ticket_templates (
            template_id      bigint GENERATED ALWAYS AS IDENTITY,
            service_class_id bigint NOT NULL,
            template_name    text NOT NULL,
            baggage_kg       integer NOT NULL,
            refundable       boolean NOT NULL,
            changeable       boolean NOT NULL,
            CONSTRAINT ticket_templates_pk PRIMARY KEY (template_id),
            CONSTRAINT ticket_templates_service_class_id_fk
                FOREIGN KEY (service_class_id) REFERENCES service_classes (service_class_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT ticket_templates_template_name_len_ck
                CHECK (char_length(template_name) BETWEEN 1 AND 80),
            CONSTRAINT ticket_templates_baggage_kg_ck CHECK (baggage_kg >= 0),
            CONSTRAINT ticket_templates_service_class_id_template_name_uq
                UNIQUE (service_class_id, template_name)
        );
        COMMENT ON TABLE ticket_templates IS
            'Шаблоны тарифов: условия перевозки для класса обслуживания. '
            'Цена и запас мест задаются не здесь, а в flight_fares для конкретного рейса.';

        CREATE TABLE discounts (
            discount_id    bigint GENERATED ALWAYS AS IDENTITY,
            name           text NOT NULL,
            discount_type  text NOT NULL,
            discount_value numeric(12, 2) NOT NULL,
            start_date     timestamptz NOT NULL,
            end_date       timestamptz NOT NULL,
            CONSTRAINT discounts_pk PRIMARY KEY (discount_id),
            CONSTRAINT discounts_name_len_ck CHECK (char_length(name) BETWEEN 1 AND 80),
            CONSTRAINT discounts_discount_type_ck CHECK (discount_type IN ('percent', 'fixed')),
            CONSTRAINT discounts_discount_value_ck CHECK (
                (discount_type = 'percent' AND discount_value > 0 AND discount_value <= 100)
                OR (discount_type = 'fixed' AND discount_value > 0)
            ),
            CONSTRAINT discounts_dates_ck CHECK (end_date > start_date)
        );
        COMMENT ON TABLE discounts IS
            'Скидки. discount_type: percent — процент от цены (0..100), fixed — сумма в рублях.';

        -- ===== 2. Расписание и тарифы =====

        CREATE TABLE flights (
            flight_id            bigint GENERATED ALWAYS AS IDENTITY,
            flight_number        text NOT NULL,
            departure_airport_id bigint NOT NULL,
            arrival_airport_id   bigint NOT NULL,
            aircraft_id          bigint NOT NULL,
            departure_time       timestamptz NOT NULL,
            arrival_time         timestamptz NOT NULL,
            CONSTRAINT flights_pk PRIMARY KEY (flight_id),
            CONSTRAINT flights_flight_number_format_ck
                CHECK (flight_number ~ '^[A-Z]{2}[0-9]{1,4}$'),
            CONSTRAINT flights_time_order_ck CHECK (arrival_time > departure_time),
            CONSTRAINT flights_distinct_airports_ck
                CHECK (departure_airport_id <> arrival_airport_id),
            CONSTRAINT flights_departure_airport_id_fk
                FOREIGN KEY (departure_airport_id) REFERENCES airports (airport_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT flights_arrival_airport_id_fk
                FOREIGN KEY (arrival_airport_id) REFERENCES airports (airport_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT flights_aircraft_id_fk
                FOREIGN KEY (aircraft_id) REFERENCES aircraft (aircraft_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT flights_flight_number_departure_time_uq
                UNIQUE (flight_number, departure_time),
            CONSTRAINT flights_aircraft_no_overlap_ex EXCLUDE USING gist (
                aircraft_id WITH =,
                tstzrange(departure_time, arrival_time) WITH &&
            )
        );
        COMMENT ON TABLE flights IS
            'Рейсы. Один самолёт не может выполнять пересекающиеся по времени рейсы.';

        -- FK departure_airport_id и arrival_airport_id: индексы для проверки ссылок
        -- при удалении аэропорта. FK aircraft_id обслуживает GiST-индекс ограничения
        -- flights_aircraft_no_overlap_ex, отдельный индекс не нужен.
        CREATE INDEX ix_flights_departure_airport_id ON flights (departure_airport_id);
        CREATE INDEX ix_flights_arrival_airport_id ON flights (arrival_airport_id);

        CREATE TABLE flight_fares (
            flight_fare_id  bigint GENERATED ALWAYS AS IDENTITY,
            flight_id       bigint NOT NULL,
            template_id     bigint NOT NULL,
            price           numeric(12, 2) NOT NULL,
            available_seats integer NOT NULL,
            CONSTRAINT flight_fares_pk PRIMARY KEY (flight_fare_id),
            CONSTRAINT flight_fares_flight_id_fk
                FOREIGN KEY (flight_id) REFERENCES flights (flight_id)
                ON DELETE CASCADE ON UPDATE NO ACTION,
            CONSTRAINT flight_fares_template_id_fk
                FOREIGN KEY (template_id) REFERENCES ticket_templates (template_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT flight_fares_price_ck CHECK (price >= 0),
            CONSTRAINT flight_fares_available_seats_ck CHECK (available_seats >= 0),
            CONSTRAINT flight_fares_flight_id_template_id_uq UNIQUE (flight_id, template_id)
        );
        COMMENT ON TABLE flight_fares IS
            'Тарифы на рейс: цена и запас мест одного шаблона тарифа. '
            'Удаляется вместе с рейсом, если по нему не продано ни одного билета.';
        COMMENT ON COLUMN flight_fares.available_seats IS
            'Сколько мест ещё можно продать по тарифу. Списывает и возвращает book_flight '
            'и cancel_booking.';

        CREATE TABLE fare_discounts (
            flight_fare_id bigint NOT NULL,
            discount_id    bigint NOT NULL,
            CONSTRAINT fare_discounts_pk PRIMARY KEY (flight_fare_id, discount_id),
            CONSTRAINT fare_discounts_flight_fare_id_fk
                FOREIGN KEY (flight_fare_id) REFERENCES flight_fares (flight_fare_id)
                ON DELETE CASCADE ON UPDATE NO ACTION,
            CONSTRAINT fare_discounts_discount_id_fk
                FOREIGN KEY (discount_id) REFERENCES discounts (discount_id)
                ON DELETE CASCADE ON UPDATE NO ACTION
        );
        COMMENT ON TABLE fare_discounts IS 'Какие скидки действуют на какой тариф (M:N).';
        -- FK flight_fare_id — первый столбец первичного ключа, отдельный индекс не нужен.
        CREATE INDEX ix_fare_discounts_discount_id ON fare_discounts (discount_id);

        CREATE TABLE price_history (
            price_history_id bigint GENERATED ALWAYS AS IDENTITY,
            flight_fare_id   bigint NOT NULL,
            price            numeric(12, 2) NOT NULL,
            changed_at       timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT price_history_pk PRIMARY KEY (price_history_id),
            CONSTRAINT price_history_flight_fare_id_fk
                FOREIGN KEY (flight_fare_id) REFERENCES flight_fares (flight_fare_id)
                ON DELETE CASCADE ON UPDATE NO ACTION,
            CONSTRAINT price_history_price_ck CHECK (price >= 0)
        );
        COMMENT ON TABLE price_history IS
            'История цены тарифа. Заполняется только триггером; прикладная роль лишь читает.';
        CREATE INDEX ix_price_history_flight_fare_id ON price_history (flight_fare_id);

        -- ===== 3. Продажа =====

        CREATE TABLE passengers (
            passenger_id    bigint GENERATED ALWAYS AS IDENTITY,
            first_name      text NOT NULL,
            last_name       text NOT NULL,
            passport_number text NOT NULL,
            CONSTRAINT passengers_pk PRIMARY KEY (passenger_id),
            CONSTRAINT passengers_first_name_len_ck
                CHECK (char_length(first_name) BETWEEN 1 AND 60),
            CONSTRAINT passengers_last_name_len_ck CHECK (char_length(last_name) BETWEEN 1 AND 60),
            CONSTRAINT passengers_passport_number_format_ck CHECK (passport_number ~ '^[0-9]{10}$'),
            CONSTRAINT passengers_passport_number_uq UNIQUE (passport_number)
        );
        COMMENT ON TABLE passengers IS
            'Пассажиры. Человек определяется по паспорту и может летать несколькими рейсами.';

        CREATE TABLE bookings (
            booking_id   bigint GENERATED ALWAYS AS IDENTITY,
            booking_code text NOT NULL,
            created_at   timestamptz NOT NULL DEFAULT now(),
            status       text NOT NULL,
            CONSTRAINT bookings_pk PRIMARY KEY (booking_id),
            CONSTRAINT bookings_booking_code_format_ck CHECK (booking_code ~ '^[A-Z0-9]{6}$'),
            CONSTRAINT bookings_booking_code_uq UNIQUE (booking_code)
        );
        COMMENT ON TABLE bookings IS
            'Брони. В версии 1 status — свободный текст; словарь статусов появляется в 0002.';

        -- Номер ряда без ведущих нулей: место ищется в v_flight_seat_map по строковому
        -- совпадению, поэтому формат билета должен совпадать с форматом компоновки.
        CREATE TABLE tickets (
            ticket_id       bigint GENERATED ALWAYS AS IDENTITY,
            booking_id      bigint NOT NULL,
            passenger_id    bigint NOT NULL,
            flight_id       bigint NOT NULL,
            flight_fare_id  bigint NOT NULL,
            seat_number     text NOT NULL,
            price           numeric(12, 2) NOT NULL,
            discount_id     bigint,
            discount_amount numeric(12, 2) NOT NULL DEFAULT 0,
            CONSTRAINT tickets_pk PRIMARY KEY (ticket_id),
            CONSTRAINT tickets_booking_id_fk
                FOREIGN KEY (booking_id) REFERENCES bookings (booking_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT tickets_passenger_id_fk
                FOREIGN KEY (passenger_id) REFERENCES passengers (passenger_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT tickets_flight_id_fk
                FOREIGN KEY (flight_id) REFERENCES flights (flight_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT tickets_flight_fare_id_fk
                FOREIGN KEY (flight_fare_id) REFERENCES flight_fares (flight_fare_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT tickets_discount_id_fk
                FOREIGN KEY (discount_id) REFERENCES discounts (discount_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT tickets_seat_number_format_ck CHECK (seat_number ~ '^[1-9][0-9]{0,2}[A-F]$'),
            CONSTRAINT tickets_price_ck CHECK (price >= 0),
            CONSTRAINT tickets_discount_amount_ck
                CHECK (discount_amount >= 0 AND discount_amount <= price)
        );
        COMMENT ON TABLE tickets IS
            'Билеты. price и discount_amount — снимок условий на момент покупки. '
            'flight_id повторяет рейс тарифа: денормализация ради уникальности места.';
        -- FK flight_id, booking_id, passenger_id, flight_fare_id, discount_id.
        CREATE INDEX ix_tickets_booking_id ON tickets (booking_id);
        CREATE INDEX ix_tickets_passenger_id ON tickets (passenger_id);
        CREATE INDEX ix_tickets_flight_id ON tickets (flight_id);
        CREATE INDEX ix_tickets_flight_fare_id ON tickets (flight_fare_id);
        CREATE INDEX ix_tickets_discount_id ON tickets (discount_id);

        -- ===== 4. Аудит =====

        CREATE TABLE audit_log (
            audit_id     bigint GENERATED ALWAYS AS IDENTITY,
            table_name   text NOT NULL,
            operation    text NOT NULL,
            row_pk       bigint NOT NULL,
            changed_at   timestamptz NOT NULL DEFAULT now(),
            changed_data jsonb NOT NULL,
            CONSTRAINT audit_log_pk PRIMARY KEY (audit_id),
            CONSTRAINT audit_log_operation_ck CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE'))
        );
        COMMENT ON TABLE audit_log IS
            'Журнал изменений брони, билетов и платежей. Пишут только триггеры; '
            'прикладная роль может лишь читать. Ссылок на бизнес-таблицы нет намеренно: '
            'запись переживает удаление строки, к которой относится.';
        COMMENT ON COLUMN audit_log.changed_data IS
            'jsonb вида {"столбец": {"old": …, "new": …}}: для INSERT — новая строка, '
            'для UPDATE — только изменившиеся столбцы, для DELETE — удалённая строка.';
        """
    )

    op.execute(
        r"""
        -- Аудит пишется от имени владельца схемы (SECURITY DEFINER): прикладной роли
        -- не нужны права на audit_log, и она не может ни добавить, ни изменить запись журнала.
        CREATE OR REPLACE FUNCTION audit_row() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $func$
        DECLARE
            old_data jsonb := CASE WHEN TG_OP IN ('UPDATE', 'DELETE') THEN to_jsonb(OLD) END;
            new_data jsonb := CASE WHEN TG_OP IN ('INSERT', 'UPDATE') THEN to_jsonb(NEW) END;
            changes  jsonb;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                SELECT coalesce(
                           jsonb_object_agg(key, jsonb_build_object(
                               'old', old_data -> key, 'new', value)),
                           '{}'::jsonb)
                  INTO changes
                  FROM jsonb_each(new_data) AS changed (key, value)
                 WHERE value IS DISTINCT FROM old_data -> key;
                IF changes = '{}'::jsonb THEN
                    RETURN NULL;  -- строка не изменилась: записи в журнале не нужно
                END IF;
            ELSIF TG_OP = 'DELETE' THEN
                SELECT jsonb_object_agg(key, jsonb_build_object(
                           'old', value, 'new', 'null'::jsonb))
                  INTO changes
                  FROM jsonb_each(old_data) AS deleted (key, value);
            ELSE
                SELECT jsonb_object_agg(key, jsonb_build_object(
                           'old', 'null'::jsonb, 'new', value))
                  INTO changes
                  FROM jsonb_each(new_data) AS inserted (key, value);
            END IF;

            INSERT INTO audit_log (table_name, operation, row_pk, changed_data)
            VALUES (TG_TABLE_NAME, TG_OP,
                    (coalesce(new_data, old_data) ->> TG_ARGV[0])::bigint, changes);
            RETURN NULL;  -- для AFTER-триггера возвращаемое значение не используется
        END
        $func$;

        CREATE TRIGGER bookings_audit_trg AFTER INSERT OR UPDATE OR DELETE ON bookings
            FOR EACH ROW EXECUTE FUNCTION audit_row('booking_id');

        CREATE TRIGGER tickets_audit_trg AFTER INSERT OR UPDATE OR DELETE ON tickets
            FOR EACH ROW EXECUTE FUNCTION audit_row('ticket_id');

        -- История цены. Функция SECURITY DEFINER: цену в price_history пишет только триггер.
        -- OLD не читается вне ветки UPDATE: в INSERT-срабатывании эта переменная пуста.
        CREATE OR REPLACE FUNCTION flight_fares_log_price() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $func$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF NEW.price = OLD.price THEN
                    RETURN NULL;
                END IF;
            END IF;
            INSERT INTO price_history (flight_fare_id, price)
            VALUES (NEW.flight_fare_id, NEW.price);
            RETURN NULL;
        END
        $func$;

        CREATE TRIGGER flight_fares_price_log_trg AFTER INSERT OR UPDATE OF price
            ON flight_fares FOR EACH ROW EXECUTE FUNCTION flight_fares_log_price();
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE tickets, passengers, bookings,
                   price_history, fare_discounts, flight_fares, flights,
                   ticket_templates, discounts, service_classes, aircraft, airports,
                   audit_log;
        DROP FUNCTION flight_fares_log_price();
        DROP FUNCTION audit_row();
        -- Расширение btree_gist не удаляем: его могла создать и другая часть системы.
        """
    )
