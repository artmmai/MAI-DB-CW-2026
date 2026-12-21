"""logic: бизнес-функции, представления, права прикладной роли

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-13

Серверная логика. Функции бизнес-операций — SECURITY DEFINER: они выполняются
от имени владельца схемы, поэтому прикладная роль меняет брони, билеты и платежи
только через них и не может обойти правила напрямую.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        r"""
        -- ===== 1. Представления =====
        -- security_invoker: представление читает строки с правами того, кто к нему обратился.

        CREATE VIEW v_flight_occupancy WITH (security_invoker = true) AS
        SELECT f.flight_id,
               f.flight_number,
               dep.iata_code AS departure_iata,
               arr.iata_code AS arrival_iata,
               f.departure_time,
               a.capacity,
               count(t.ticket_id) FILTER (WHERE t.status IN ('reserved', 'issued'))
                   AS seats_taken,
               coalesce(sum(t.price - t.discount_amount) FILTER (WHERE t.status = 'issued'), 0)
                   AS revenue,
               round(
                   100.0 * count(t.ticket_id) FILTER (WHERE t.status IN ('reserved', 'issued'))
                   / a.capacity, 1
               ) AS load_factor
          FROM flights f
          JOIN airports dep ON dep.airport_id = f.departure_airport_id
          JOIN airports arr ON arr.airport_id = f.arrival_airport_id
          JOIN aircraft a ON a.aircraft_id = f.aircraft_id
          LEFT JOIN tickets t ON t.flight_id = f.flight_id
         GROUP BY f.flight_id, f.flight_number, dep.iata_code, arr.iata_code,
                  f.departure_time, a.capacity;
        COMMENT ON VIEW v_flight_occupancy IS
            'Загрузка рейсов: продано мест, выручка по оплаченным билетам, коэффициент загрузки.';

        CREATE VIEW v_booking_summary WITH (security_invoker = true) AS
        SELECT b.booking_id,
               b.booking_code,
               b.created_at,
               b.status,
               count(t.ticket_id) AS ticket_count,
               count(t.ticket_id) FILTER (WHERE t.status = 'issued') AS issued_count,
               coalesce(sum(t.price - t.discount_amount)
                        FILTER (WHERE t.status IN ('reserved', 'issued')), 0) AS total_amount,
               string_agg(DISTINCT f.flight_number, ', ') AS flight_numbers,
               p.status AS payment_status,
               p.method AS payment_method,
               p.paid_at,
               p.refunded_at
          FROM bookings b
          LEFT JOIN tickets t ON t.booking_id = b.booking_id
          LEFT JOIN flights f ON f.flight_id = t.flight_id
          LEFT JOIN payments p ON p.booking_id = b.booking_id
         GROUP BY b.booking_id, p.payment_id;
        COMMENT ON VIEW v_booking_summary IS
            'Бронь одной строкой: число билетов, сумма, статусы оплаты, номера рейсов.';

        -- Компоновка кабин: 6 кресел в ряду, рядов столько, сколько нужно для capacity.
        CREATE VIEW v_flight_seat_map WITH (security_invoker = true) AS
        SELECT f.flight_id,
               r.row_num::text || l.letter AS seat_number,
               EXISTS (
                   SELECT 1 FROM tickets t
                    WHERE t.flight_id = f.flight_id
                      AND t.seat_number = r.row_num::text || l.letter
                      AND t.status IN ('reserved', 'issued')
               ) AS taken
          FROM flights f
          JOIN aircraft a ON a.aircraft_id = f.aircraft_id
          CROSS JOIN LATERAL generate_series(1, ceil(a.capacity / 6.0)::integer)
              AS r (row_num)
          CROSS JOIN LATERAL unnest(ARRAY['A', 'B', 'C', 'D', 'E', 'F']) WITH ORDINALITY
              AS l (letter, ord)
         WHERE (r.row_num - 1) * 6 + l.ord <= a.capacity;
        COMMENT ON VIEW v_flight_seat_map IS
            'Все места рейса и признак занятости. Единственное описание компоновки: '
            'book_flight сверяет место с этим представлением.';

        -- ===== 2. Материализованное представление для отчётов =====

        CREATE MATERIALIZED VIEW mv_route_revenue AS
        WITH monthly AS (
            SELECT dep.iata_code AS departure_iata,
                   arr.iata_code AS arrival_iata,
                   date_trunc('month', f.departure_time) AS month,
                   count(*) AS tickets_sold,
                   sum(t.price - t.discount_amount) AS revenue
              FROM tickets t
              JOIN flights f ON f.flight_id = t.flight_id
              JOIN airports dep ON dep.airport_id = f.departure_airport_id
              JOIN airports arr ON arr.airport_id = f.arrival_airport_id
             WHERE t.status = 'issued'
             GROUP BY dep.iata_code, arr.iata_code, date_trunc('month', f.departure_time)
        )
        SELECT departure_iata,
               arrival_iata,
               month,
               tickets_sold,
               revenue,
               lag(revenue) OVER w AS prev_revenue,
               round(
                   100.0 * (revenue - lag(revenue) OVER w) / NULLIF(lag(revenue) OVER w, 0), 1
               ) AS revenue_change_pct
          FROM monthly
        WINDOW w AS (PARTITION BY departure_iata, arrival_iata ORDER BY month);
        COMMENT ON MATERIALIZED VIEW mv_route_revenue IS
            'Выручка по маршрутам и месяцам вылета с изменением к предыдущему месяцу. '
            'Обновляется функцией refresh_analytics().';
        -- Уникальный индекс обязателен для REFRESH … CONCURRENTLY.
        CREATE UNIQUE INDEX mv_route_revenue_route_month_uq
            ON mv_route_revenue (departure_iata, arrival_iata, month);
        """
    )

    op.execute(
        r"""
        -- ===== 3. Составные бизнес-операции =====

        CREATE OR REPLACE FUNCTION book_flight(
            p_flight_fare_id bigint,
            p_items jsonb,
            p_discount_id bigint DEFAULT NULL
        ) RETURNS text
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $func$
        DECLARE
            v_count           integer := jsonb_array_length(p_items);
            v_seats           text[];
            v_distinct_seats  integer;
            v_distinct_people integer;
            v_fare            flight_fares%ROWTYPE;
            v_discount        discounts%ROWTYPE;
            v_discount_amount numeric(12, 2) := 0;
            v_booking_id      bookings.booking_id%TYPE;
            v_booking_code    bookings.booking_code%TYPE;
            v_attempts        integer := 0;
            v_item            jsonb;
        BEGIN
            -- 1. Запрос осмыслен: каждый пассажир со своим местом, без повторов.
            IF p_items IS NULL OR jsonb_typeof(p_items) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'p_items должен быть массивом пассажиров'
                    USING ERRCODE = 'U0006';
            END IF;
            IF v_count = 0 THEN
                RAISE EXCEPTION 'Нужен хотя бы один пассажир с местом'
                    USING ERRCODE = 'U0006';
            END IF;
            IF EXISTS (
                SELECT 1
                  FROM jsonb_array_elements(p_items) AS item
                 WHERE item ->> 'seat' IS NULL
                    OR item ->> 'first_name' IS NULL
                    OR item ->> 'last_name' IS NULL
                    OR item ->> 'passport_number' IS NULL
            ) THEN
                RAISE EXCEPTION 'У пассажира не заполнены имя, фамилия, паспорт или место'
                    USING ERRCODE = 'U0006';
            END IF;

            SELECT count(DISTINCT item ->> 'seat'),
                   count(DISTINCT item ->> 'passport_number'),
                   array_agg(item ->> 'seat')
              INTO v_distinct_seats, v_distinct_people, v_seats
              FROM jsonb_array_elements(p_items) AS item;
            IF v_distinct_seats <> v_count OR v_distinct_people <> v_count THEN
                RAISE EXCEPTION 'Места или пассажиры в запросе повторяются'
                    USING ERRCODE = 'U0006';
            END IF;

            -- 2. Списываем места одной операцией. UPDATE блокирует строку тарифа
            --    до конца транзакции, а условие available_seats >= n повторно
            --    проверяется после ожидания блокировки: конкурент, оставшийся без мест,
            --    получает отказ, а не отрицательный остаток.
            UPDATE flight_fares
               SET available_seats = available_seats - v_count
             WHERE flight_fare_id = p_flight_fare_id
               AND available_seats >= v_count
            RETURNING * INTO v_fare;

            IF NOT FOUND THEN
                IF NOT EXISTS (
                    SELECT 1 FROM flight_fares WHERE flight_fare_id = p_flight_fare_id
                ) THEN
                    RAISE EXCEPTION 'Тариф % не найден', p_flight_fare_id
                        USING ERRCODE = 'no_data_found';
                END IF;
                RAISE EXCEPTION 'В тарифе % свободных мест меньше, чем %',
                    p_flight_fare_id, v_count USING ERRCODE = 'U0001';
            END IF;

            -- 3. Места существуют в компоновке самолёта. Занятость места защищает
            --    уникальный индекс tickets_active_seat_uq: при конфликте транзакция
            --    целиком откатится, включая списание мест.
            IF (SELECT count(*)
                  FROM v_flight_seat_map
                 WHERE flight_id = v_fare.flight_id AND seat_number = ANY (v_seats)) <> v_count
            THEN
                RAISE EXCEPTION 'Среди мест % есть отсутствующие в компоновке самолёта', v_seats
                    USING ERRCODE = 'U0008';
            END IF;

            -- 4. Скидка действует, только если привязана к тарифу и её срок не истёк.
            IF p_discount_id IS NOT NULL THEN
                SELECT d.* INTO v_discount
                  FROM fare_discounts fd
                  JOIN discounts d ON d.discount_id = fd.discount_id
                 WHERE fd.flight_fare_id = p_flight_fare_id
                   AND fd.discount_id = p_discount_id
                   AND now() >= d.start_date
                   AND now() < d.end_date;
                IF NOT FOUND THEN
                    RAISE EXCEPTION
                        'Скидка % не привязана к тарифу % или не действует сейчас',
                        p_discount_id, p_flight_fare_id USING ERRCODE = 'U0002';
                END IF;
                v_discount_amount := CASE
                    WHEN v_discount.discount_type = 'percent'
                        THEN round(v_fare.price * v_discount.discount_value / 100, 2)
                    ELSE least(v_discount.discount_value, v_fare.price)
                END;
            END IF;

            -- 5. Бронь и платёж в статусе pending.
            LOOP
                v_booking_code := upper(substr(
                    md5(random()::text || clock_timestamp()::text), 1, 6));
                BEGIN
                    INSERT INTO bookings (booking_code, status)
                    VALUES (v_booking_code, 'pending')
                    RETURNING booking_id INTO v_booking_id;
                    EXIT;
                EXCEPTION
                    WHEN unique_violation THEN
                        -- Шестисимвольный код случаен и может совпасть: пробуем ещё раз.
                        v_attempts := v_attempts + 1;
                        IF v_attempts >= 3 THEN
                            RAISE;
                        END IF;
                END;
            END LOOP;

            INSERT INTO payments (booking_id, amount, status)
            VALUES (v_booking_id, (v_fare.price - v_discount_amount) * v_count, 'pending');

            -- 6. Пассажиры: существующий пассажир узнаётся по паспорту. Порядок واحد
            --    у всех конкурентов, поэтому взаимоблокировка исключена.
            FOR v_item IN
                SELECT item FROM jsonb_array_elements(p_items) AS item
                 ORDER BY item ->> 'passport_number'
            LOOP
                INSERT INTO passengers (first_name, last_name, passport_number)
                VALUES (v_item ->> 'first_name', v_item ->> 'last_name',
                        v_item ->> 'passport_number')
                ON CONFLICT (passport_number) DO UPDATE
                    SET first_name = EXCLUDED.first_name, last_name = EXCLUDED.last_name;
            END LOOP;

            -- 7. Билеты. Места вставляются по возрастанию номера по той же причине.
            FOR v_item IN
                SELECT item FROM jsonb_array_elements(p_items) AS item
                 ORDER BY item ->> 'seat', item ->> 'passport_number'
            LOOP
                INSERT INTO tickets (booking_id, passenger_id, flight_id, flight_fare_id,
                                     seat_number, price, discount_id, discount_amount, status)
                SELECT v_booking_id, p.passenger_id, v_fare.flight_id, v_fare.flight_fare_id,
                       v_item ->> 'seat', v_fare.price, p_discount_id, v_discount_amount,
                       'reserved'
                  FROM passengers p
                 WHERE p.passport_number = v_item ->> 'passport_number';
            END LOOP;

            RETURN v_booking_code;
        END
        $func$;
        COMMENT ON FUNCTION book_flight(bigint, jsonb, bigint) IS
            'Бронирует места по тарифу: бронь + платёж (pending) + билеты (reserved), '
            'списывает места, фиксирует цену и скидку на момент покупки. '
            'p_items: [{"seat", "first_name", "last_name", "passport_number"}]. '
            'Возвращает код брони.';

        CREATE OR REPLACE FUNCTION pay_booking(
            p_booking_code text,
            p_method text,
            p_external_ref text DEFAULT NULL
        ) RETURNS void
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $func$
        DECLARE
            v_booking bookings%ROWTYPE;
        BEGIN
            -- Бронь блокируется до конца транзакции: оплата и отмена одной брони
            -- выполняются строго по очереди, вторая видит результат первой.
            SELECT * INTO v_booking
              FROM bookings b
             WHERE b.booking_code = p_booking_code
               FOR NO KEY UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Бронь % не найдена', p_booking_code
                    USING ERRCODE = 'no_data_found';
            END IF;
            IF v_booking.status <> 'pending' THEN
                RAISE EXCEPTION 'Бронь % не ожидает оплаты, её статус — %',
                    p_booking_code, v_booking.status USING ERRCODE = 'U0003';
            END IF;

            UPDATE payments
               SET status = 'succeeded', method = p_method, paid_at = now(),
                   external_ref = p_external_ref
             WHERE booking_id = v_booking.booking_id AND status = 'pending';
            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'У брони % нет платежа в статусе pending: данные рассогласованы',
                    p_booking_code USING ERRCODE = 'U0009';
            END IF;

            UPDATE bookings SET status = 'paid' WHERE booking_id = v_booking.booking_id;
            UPDATE tickets SET status = 'issued'
             WHERE booking_id = v_booking.booking_id AND status = 'reserved';
        END
        $func$;
        COMMENT ON FUNCTION pay_booking(text, text, text) IS
            'Оплачивает бронь со статусом pending: платёж succeeded, бронь paid, '
            'билеты issued. Повторная оплата невозможна.';

        CREATE OR REPLACE FUNCTION cancel_booking(p_booking_code text) RETURNS void
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $func$
        DECLARE
            v_booking bookings%ROWTYPE;
        BEGIN
            SELECT * INTO v_booking
              FROM bookings b
             WHERE b.booking_code = p_booking_code
               FOR NO KEY UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Бронь % не найдена', p_booking_code
                    USING ERRCODE = 'no_data_found';
            END IF;
            IF v_booking.status = 'cancelled' THEN
                RAISE EXCEPTION 'Бронь % уже отменена', p_booking_code
                    USING ERRCODE = 'U0004';
            END IF;
            IF EXISTS (
                SELECT 1
                  FROM tickets t
                  JOIN flights f ON f.flight_id = t.flight_id
                 WHERE t.booking_id = v_booking.booking_id
                   AND f.departure_time <= now()
            ) THEN
                RAISE EXCEPTION 'Рейс по брони % уже отправился, отмена невозможна',
                    p_booking_code USING ERRCODE = 'U0010';
            END IF;

            IF v_booking.status = 'paid' THEN
                -- Возврат денег возможен только по возвратным тарифам.
                IF EXISTS (
                    SELECT 1
                      FROM tickets t
                      JOIN flight_fares ff ON ff.flight_fare_id = t.flight_fare_id
                      JOIN ticket_templates tt ON tt.template_id = ff.template_id
                     WHERE t.booking_id = v_booking.booking_id
                       AND NOT tt.refundable
                ) THEN
                    RAISE EXCEPTION 'В брони % есть билеты по невозвратному тарифу',
                        p_booking_code USING ERRCODE = 'U0005';
                END IF;

                UPDATE tickets SET status = 'refunded'
                 WHERE booking_id = v_booking.booking_id AND status = 'issued';
                UPDATE payments SET status = 'refunded', refunded_at = now()
                 WHERE booking_id = v_booking.booking_id AND status = 'succeeded';
            ELSE
                UPDATE tickets SET status = 'cancelled'
                 WHERE booking_id = v_booking.booking_id AND status = 'reserved';
                UPDATE payments SET status = 'cancelled'
                 WHERE booking_id = v_booking.booking_id AND status = 'pending';
            END IF;
            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'Платёж брони % не соответствует её статусу: данные рассогласованы',
                    p_booking_code USING ERRCODE = 'U0009';
            END IF;

            UPDATE bookings SET status = 'cancelled' WHERE booking_id = v_booking.booking_id;

            -- Места возвращаются в тариф ровно один раз: у билета нет обратного
            -- перехода статуса, поэтому повторный возврат невозможен.
            UPDATE flight_fares ff
               SET available_seats = available_seats + freed.seats
              FROM (
                  SELECT flight_fare_id, count(*) AS seats
                    FROM tickets
                   WHERE booking_id = v_booking.booking_id
                     AND status IN ('refunded', 'cancelled')
                   GROUP BY flight_fare_id
              ) AS freed
             WHERE ff.flight_fare_id = freed.flight_fare_id;
        END
        $func$;
        COMMENT ON FUNCTION cancel_booking(text) IS
            'Отменяет бронь: неоплаченная — билеты cancelled, платёж cancelled; '
            'оплаченная — возврат (билеты refunded) только по возвратным тарифам. '
            'Места возвращаются в тариф.';

        CREATE OR REPLACE FUNCTION refresh_analytics() RETURNS void
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $func$
            REFRESH MATERIALIZED VIEW CONCURRENTLY mv_route_revenue
        $func$;
        COMMENT ON FUNCTION refresh_analytics() IS
            'Пересчитывает mv_route_revenue без блокировки читателей. '
            'Владелец представления — роль миграций, отсюда SECURITY DEFINER.';

        -- ===== 4. Права прикладной роли =====
        -- Чтение — всего. Прямое изменение — только справочники, расписание и тарифы.
        -- Брони, билеты и платежи меняются исключительно бизнес-функциями;
        -- аудит и история цены для прикладной роли доступны только на чтение.
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO app_user;
        GRANT SELECT ON mv_route_revenue TO app_user;
        GRANT INSERT, UPDATE, DELETE ON
            airports, aircraft, service_classes, ticket_templates, discounts,
            flights, flight_fares, fare_discounts
            TO app_user;
        GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO app_user;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM app_user;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM app_user;

        DROP MATERIALIZED VIEW mv_route_revenue;
        DROP VIEW v_flight_seat_map, v_booking_summary, v_flight_occupancy;

        DROP FUNCTION refresh_analytics();
        DROP FUNCTION cancel_booking(text);
        DROP FUNCTION pay_booking(text, text, text);
        DROP FUNCTION book_flight(bigint, jsonb, bigint);
        """
    )
