"""lifecycle: платежи, статусы билетов, составные ключи

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-13

Меняет структуру существующих таблиц с сохранением данных.
До миграции база версии 1 должна содержать непротиворечивые данные.

Миграция атомарна: либо применяется целиком, либо база остаётся в версии 1.
Поэтому индексы строятся обычным способом, внутри транзакции под lock_timeout
(таблицы версии 1 невелики). Для большой нагруженной таблицы индекс выносят
в отдельную миграцию с CREATE INDEX CONCURRENTLY — так сделано в 0004.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        r"""
        -- ===== 0. Данные версии 1 проверяем до любых изменений =====
        -- Ошибка здесь откатывает миграцию целиком: база остаётся в версии 1.

        DO $do$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM bookings
                 WHERE status IS NULL OR status NOT IN ('confirmed', 'cancelled')
            ) THEN
                RAISE EXCEPTION
                    'В bookings.status есть значения вне словаря версии 1 (confirmed, '
                    'cancelled). Приведите данные к словарю и повторите миграцию.';
            END IF;
        END
        $do$;

        DO $do$
        DECLARE
            v_wrong_fare     integer;
            v_wrong_discount integer;
        BEGIN
            SELECT count(*) INTO v_wrong_fare
              FROM tickets t
             WHERE NOT EXISTS (
                       SELECT 1 FROM flight_fares ff
                        WHERE ff.flight_fare_id = t.flight_fare_id
                          AND ff.flight_id = t.flight_id);
            IF v_wrong_fare > 0 THEN
                RAISE EXCEPTION
                    'Есть % билетов, у которых тариф относится к другому рейсу',
                    v_wrong_fare;
            END IF;

            SELECT count(*) INTO v_wrong_discount
              FROM tickets t
             WHERE t.discount_id IS NOT NULL
               AND NOT EXISTS (
                       SELECT 1 FROM fare_discounts fd
                        WHERE fd.flight_fare_id = t.flight_fare_id
                          AND fd.discount_id = t.discount_id);
            IF v_wrong_discount > 0 THEN
                RAISE EXCEPTION
                    'Есть % билетов со скидкой, не привязанной к их тарифу',
                    v_wrong_discount;
            END IF;
        END
        $do$;

        -- ===== 1. Статус билета: столбец → данные → ограничения =====

        ALTER TABLE tickets ADD COLUMN status text;
        COMMENT ON COLUMN tickets.status IS
            'reserved — место забронировано, оплаты ещё нет; issued — оплачен; '
            'refunded — возврат; cancelled — отменён до оплаты. Место занято '
            'только в статусах reserved и issued.';

        UPDATE tickets t
           SET status = CASE WHEN b.status = 'cancelled' THEN 'cancelled' ELSE 'issued' END
          FROM bookings b
         WHERE b.booking_id = t.booking_id;

        -- NOT VALID: ограничение добавляется без просмотра таблицы, затем проверяется
        -- отдельной командой, не блокирующей чтение и запись.
        ALTER TABLE tickets
            ADD CONSTRAINT tickets_status_ck
            CHECK (status IN ('reserved', 'issued', 'refunded', 'cancelled')) NOT VALID;
        ALTER TABLE tickets ADD CONSTRAINT tickets_status_nn CHECK (status IS NOT NULL) NOT VALID;
        ALTER TABLE tickets VALIDATE CONSTRAINT tickets_status_ck;
        ALTER TABLE tickets VALIDATE CONSTRAINT tickets_status_nn;
        -- SET NOT NULL опирается на проверенное ограничение и не пересматривает таблицу.
        ALTER TABLE tickets ALTER COLUMN status SET NOT NULL;
        ALTER TABLE tickets DROP CONSTRAINT tickets_status_nn;

        UPDATE bookings SET status = 'paid' WHERE status = 'confirmed';
        ALTER TABLE bookings
            ADD CONSTRAINT bookings_status_ck
            CHECK (status IN ('pending', 'paid', 'cancelled')) NOT VALID;
        ALTER TABLE bookings VALIDATE CONSTRAINT bookings_status_ck;

        -- Дубли действующих билетов на одном месте в версии 1 ничем не запрещались.
        DO $do$
        DECLARE
            v_duplicates text;
        BEGIN
            SELECT string_agg(format('рейс %, место %', flight_id, seat_number), ', ')
              INTO v_duplicates
              FROM (
                  SELECT flight_id, seat_number
                    FROM tickets
                   WHERE status IN ('reserved', 'issued')
                   GROUP BY flight_id, seat_number
                  HAVING count(*) > 1
              ) AS d;
            IF v_duplicates IS NOT NULL THEN
                RAISE EXCEPTION
                    'На одном месте рейса несколько действующих билетов: %. '
                    'Устраните дубли до миграции.', v_duplicates;
            END IF;
        END
        $do$;
        """
    )

    op.execute(
        """
        -- ===== 2. Платёж: связь 1:1 с бронью =====

        CREATE TABLE payments (
            payment_id    bigint GENERATED ALWAYS AS IDENTITY,
            booking_id    bigint NOT NULL,
            amount        numeric(12, 2) NOT NULL,
            method        text,
            status        text NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now(),
            paid_at       timestamptz,
            refunded_at   timestamptz,
            external_ref  text,
            CONSTRAINT payments_pk PRIMARY KEY (payment_id),
            CONSTRAINT payments_booking_id_fk
                FOREIGN KEY (booking_id) REFERENCES bookings (booking_id)
                ON DELETE RESTRICT ON UPDATE NO ACTION,
            CONSTRAINT payments_booking_id_uq UNIQUE (booking_id),
            CONSTRAINT payments_amount_ck CHECK (amount >= 0),
            CONSTRAINT payments_method_ck CHECK (method IS NULL OR method IN ('card', 'sbp')),
            CONSTRAINT payments_status_ck
                CHECK (status IN ('pending', 'succeeded', 'refunded', 'cancelled')),
            CONSTRAINT payments_external_ref_len_ck
                CHECK (external_ref IS NULL OR char_length(external_ref) BETWEEN 1 AND 64),
            CONSTRAINT payments_timestamps_ck CHECK (
                (status = 'pending'   AND paid_at IS NULL AND refunded_at IS NULL)
                OR (status = 'succeeded' AND paid_at IS NOT NULL AND refunded_at IS NULL)
                OR (status = 'refunded' AND paid_at IS NOT NULL AND refunded_at IS NOT NULL)
                OR (status = 'cancelled' AND paid_at IS NULL AND refunded_at IS NULL)
            )
        );
        COMMENT ON TABLE payments IS
            'Платёж брони: ровно один на бронь (UNIQUE booking_id). Метод оплаты '
            'выбирается при оплате; NULL — способ неизвестен (перенесённые платежи).';

        CREATE TRIGGER payments_audit_trg AFTER INSERT OR UPDATE OR DELETE ON payments
            FOR EACH ROW EXECUTE FUNCTION audit_row('payment_id');

        -- Брони, оплаченные до появления платежей, получают записи о платежах.
        -- Сумма — по действующим билетам, время оплаты неизвестно: берём время создания брони.
        INSERT INTO payments (booking_id, amount, status, created_at, paid_at)
        SELECT b.booking_id,
               coalesce(sum(t.price - t.discount_amount) FILTER (WHERE t.status = 'issued'), 0),
               'succeeded', b.created_at, b.created_at
          FROM bookings b
          JOIN tickets t ON t.booking_id = b.booking_id
         WHERE b.status = 'paid'
         GROUP BY b.booking_id, b.created_at;
        """
    )

    op.execute(
        """
        -- ===== 3. Согласованность билета с тарифом: составные внешние ключи =====
        -- Ссылка «тариф своего рейса» и «скидка, привязанная к тарифу» — декларативно.
        -- Данные уже проверены в шаге 0, поэтому VALIDATE пройдёт без блокировок.

        ALTER TABLE flight_fares
            ADD CONSTRAINT flight_fares_flight_fare_id_flight_id_uq
            UNIQUE (flight_fare_id, flight_id);

        ALTER TABLE tickets DROP CONSTRAINT tickets_flight_fare_id_fk;
        ALTER TABLE tickets
            ADD CONSTRAINT tickets_flight_fare_id_flight_id_fk
            FOREIGN KEY (flight_fare_id, flight_id)
            REFERENCES flight_fares (flight_fare_id, flight_id)
            ON DELETE RESTRICT ON UPDATE NO ACTION NOT VALID;
        ALTER TABLE tickets VALIDATE CONSTRAINT tickets_flight_fare_id_flight_id_fk;

        ALTER TABLE tickets DROP CONSTRAINT tickets_discount_id_fk;
        ALTER TABLE tickets
            ADD CONSTRAINT tickets_flight_fare_id_discount_id_fk
            FOREIGN KEY (flight_fare_id, discount_id)
            REFERENCES fare_discounts (flight_fare_id, discount_id)
            ON DELETE RESTRICT ON UPDATE NO ACTION NOT VALID;
        ALTER TABLE tickets VALIDATE CONSTRAINT tickets_flight_fare_id_discount_id_fk;

        -- Одно место рейса — не более одного действующего билета. Место в билете
        -- с окончательным статусом (refunded, cancelled) снова свободно.
        CREATE UNIQUE INDEX tickets_active_seat_uq ON tickets (flight_id, seat_number)
         WHERE status IN ('reserved', 'issued');
        """
    )

    op.execute(
        r"""
        -- ===== 4. Защита билета: правила одной строки, верные для любого писателя =====

        CREATE OR REPLACE FUNCTION tickets_guard() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $func$
        BEGIN
            -- Состав билета не меняется: привязки, место и снимок цены фиксируются
            -- в момент покупки. Обмен билета не поддерживается.
            IF (NEW.booking_id, NEW.passenger_id, NEW.flight_id, NEW.flight_fare_id,
                NEW.seat_number, NEW.price, NEW.discount_id, NEW.discount_amount)
               IS DISTINCT FROM
               (OLD.booking_id, OLD.passenger_id, OLD.flight_id, OLD.flight_fare_id,
                OLD.seat_number, OLD.price, OLD.discount_id, OLD.discount_amount)
            THEN
                RAISE EXCEPTION 'Состав билета % (привязки, место, цена) не меняется', OLD.ticket_id
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;

            -- reserved → issued (оплата), reserved → cancelled (отмена до оплаты),
            -- issued → refunded (возврат). Обратных переходов нет, поэтому место
            -- возвращается в тариф ровно один раз.
            IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
                   OLD.status = 'reserved' AND NEW.status IN ('issued', 'cancelled')
                OR OLD.status = 'issued'   AND NEW.status = 'refunded'
            ) THEN
                RAISE EXCEPTION 'Недопустимый переход статуса билета %: % → %',
                    OLD.ticket_id, OLD.status, NEW.status
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;

            RETURN NEW;
        END
        $func$;

        CREATE TRIGGER tickets_guard_trg BEFORE UPDATE ON tickets
            FOR EACH ROW EXECUTE FUNCTION tickets_guard();
        """
    )


def downgrade() -> None:
    """Откат теряет данные версии 2: платежи и статусы билетов удаляются."""
    op.execute(
        """
        DROP TRIGGER tickets_guard_trg ON tickets;
        DROP FUNCTION tickets_guard();
        DROP TRIGGER payments_audit_trg ON payments;

        DROP INDEX tickets_active_seat_uq;

        ALTER TABLE tickets DROP CONSTRAINT tickets_flight_fare_id_flight_id_fk;
        ALTER TABLE tickets DROP CONSTRAINT tickets_flight_fare_id_discount_id_fk;
        ALTER TABLE flight_fares DROP CONSTRAINT flight_fares_flight_fare_id_flight_id_uq;

        ALTER TABLE tickets
            ADD CONSTRAINT tickets_flight_fare_id_fk
            FOREIGN KEY (flight_fare_id) REFERENCES flight_fares (flight_fare_id)
            ON DELETE RESTRICT ON UPDATE NO ACTION;
        ALTER TABLE tickets
            ADD CONSTRAINT tickets_discount_id_fk
            FOREIGN KEY (discount_id) REFERENCES discounts (discount_id)
            ON DELETE RESTRICT ON UPDATE NO ACTION NOT VALID;
        ALTER TABLE tickets VALIDATE CONSTRAINT tickets_discount_id_fk;

        DROP TABLE payments;

        UPDATE bookings
           SET status = CASE WHEN status = 'cancelled' THEN 'cancelled' ELSE 'confirmed' END;
        ALTER TABLE bookings DROP CONSTRAINT bookings_status_ck;
        ALTER TABLE tickets DROP CONSTRAINT tickets_status_ck;
        ALTER TABLE tickets DROP COLUMN status;
        """
    )
