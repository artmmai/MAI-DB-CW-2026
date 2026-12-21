-- Динамика цены тарифа: каждое изменение с разницей к предыдущей цене.
-- Параметры: flight_fare_id.
-- Историю ведёт триггер flight_fares_log_price: приложение лишь меняет цену.
-- NULLIF защищает от деления на ноль, если тариф когда-то был бесплатным.
SELECT h.price_history_id,
       h.price,
       h.changed_at,
       lag(h.price) OVER w AS previous_price,
       h.price - lag(h.price) OVER w AS price_change,
       round(
           100.0 * (h.price - lag(h.price) OVER w) / NULLIF(lag(h.price) OVER w, 0), 2
       ) AS change_percent
  FROM price_history h
 WHERE h.flight_fare_id = :flight_fare_id
WINDOW w AS (ORDER BY h.changed_at, h.price_history_id)
 ORDER BY h.changed_at, h.price_history_id;
