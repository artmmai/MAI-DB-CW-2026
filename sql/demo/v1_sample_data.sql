-- Демонстрационные данные версии 1 (схема миграции 0001).
--
-- Контрольный набор для проверки сохранения данных при миграции 0002:
--   alembic upgrade 0001
--   psql "$MIGRATOR_URL" -f sql/demo/v1_sample_data.sql
--   alembic upgrade head
--
-- В версии 1 у брони два статуса (confirmed, cancelled), у билета статуса нет,
-- платежей не существует. Ключи заданы явно, чтобы результат был предсказуем;
-- OVERRIDING SYSTEM VALUE разрешает явный ключ для столбца GENERATED ALWAYS,
-- а в конце последовательности сдвигаются за максимальные значения.

INSERT INTO airports (airport_id, name, city, iata_code) OVERRIDING SYSTEM VALUE VALUES
    (1, 'Шереметьево', 'Москва', 'SVO'),
    (2, 'Пулково', 'Санкт-Петербург', 'LED'),
    (3, 'Кневичи', 'Владивосток', 'VVO'),
    (4, 'Толмачёво', 'Новосибирск', 'OVB');

INSERT INTO aircraft (aircraft_id, model, registration_number, capacity)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 'Airbus A320', 'VP-BLL', 180),
    (2, 'Boeing 737-800', 'VQ-BJV', 189),
    (3, 'Sukhoi Superjet 100', 'RA-89001', 87);

INSERT INTO service_classes (service_class_id, name, description)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 'Эконом', 'Стандартное обслуживание'),
    (2, 'Бизнес', 'Повышенная комфортность'),
    (3, 'Первый', 'Индивидуальное обслуживание');

INSERT INTO ticket_templates
    (template_id, service_class_id, template_name, baggage_kg, refundable, changeable)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 1, 'Эконом Базовый', 10, false, false),
    (2, 1, 'Эконом Гибкий', 20, true, true),
    (3, 2, 'Бизнес', 30, true, true);

INSERT INTO discounts
    (discount_id, name, discount_type, discount_value, start_date, end_date)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 'Ранняя покупка', 'percent', 15, '2026-01-01 00:00+03', '2026-12-31 23:59+03'),
    (2, 'Скидка 2000', 'fixed', 2000, '2026-01-01 00:00+03', '2026-12-31 23:59+03');

INSERT INTO flights
    (flight_id, flight_number, departure_airport_id, arrival_airport_id, aircraft_id,
     departure_time, arrival_time)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 'SU100', 1, 2, 1, '2026-06-01 08:00+03', '2026-06-01 09:40+03'),
    (2, 'SU200', 1, 3, 2, '2026-06-01 09:00+03', '2026-06-01 18:30+03'),
    (3, 'SU100', 1, 2, 1, '2026-06-02 08:00+03', '2026-06-02 09:40+03'),
    (4, 'SU300', 3, 1, 2, '2026-06-03 03:00+10', '2026-06-03 05:30+10');

INSERT INTO flight_fares (flight_fare_id, flight_id, template_id, price, available_seats)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 1, 1, 5000.00, 18),
    (2, 1, 2, 12000.00, 4),
    (3, 2, 1, 25000.00, 30),
    (4, 3, 1, 5500.00, 18),
    (5, 4, 2, 30000.00, 8);

INSERT INTO fare_discounts (flight_fare_id, discount_id) VALUES
    (1, 1),
    (1, 2),
    (4, 1);

INSERT INTO passengers (passenger_id, first_name, last_name, passport_number)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 'Иван', 'Иванов', '1234567890'),
    (2, 'Пётр', 'Петров', '2345678901'),
    (3, 'Анна', 'Сидорова', '3456789012');

INSERT INTO bookings (booking_id, booking_code, created_at, status)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 'ABC123', '2026-05-10 12:00+03', 'confirmed'),
    (2, 'DEF456', '2026-05-11 09:00+03', 'cancelled'),
    (3, 'GHI789', '2026-05-12 18:00+03', 'confirmed');

INSERT INTO tickets
    (ticket_id, booking_id, passenger_id, flight_id, flight_fare_id, seat_number,
     price, discount_id, discount_amount)
    OVERRIDING SYSTEM VALUE VALUES
    (1, 1, 1, 1, 1, '12A', 5000.00, 1, 750.00),
    (2, 1, 2, 1, 1, '12B', 5000.00, NULL, 0.00),
    (3, 2, 3, 3, 4, '5C', 5500.00, 1, 825.00),
    (4, 3, 2, 2, 3, '2A', 25000.00, NULL, 0.00);

-- Явные ключи не сдвигают последовательности идентичности: делаем это вручную,
-- иначе следующий INSERT с автоключом столкнулся бы с существующим значением.
SELECT setval(pg_get_serial_sequence('airports', 'airport_id'),
              (SELECT max(airport_id) FROM airports));
SELECT setval(pg_get_serial_sequence('aircraft', 'aircraft_id'),
              (SELECT max(aircraft_id) FROM aircraft));
SELECT setval(pg_get_serial_sequence('service_classes', 'service_class_id'),
              (SELECT max(service_class_id) FROM service_classes));
SELECT setval(pg_get_serial_sequence('ticket_templates', 'template_id'),
              (SELECT max(template_id) FROM ticket_templates));
SELECT setval(pg_get_serial_sequence('discounts', 'discount_id'),
              (SELECT max(discount_id) FROM discounts));
SELECT setval(pg_get_serial_sequence('flights', 'flight_id'),
              (SELECT max(flight_id) FROM flights));
SELECT setval(pg_get_serial_sequence('flight_fares', 'flight_fare_id'),
              (SELECT max(flight_fare_id) FROM flight_fares));
SELECT setval(pg_get_serial_sequence('passengers', 'passenger_id'),
              (SELECT max(passenger_id) FROM passengers));
SELECT setval(pg_get_serial_sequence('bookings', 'booking_id'),
              (SELECT max(booking_id) FROM bookings));
SELECT setval(pg_get_serial_sequence('tickets', 'ticket_id'),
              (SELECT max(ticket_id) FROM tickets));
