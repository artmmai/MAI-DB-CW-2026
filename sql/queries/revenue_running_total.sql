-- Выручка нарастающим итогом по датам вылета.
-- Параметры: date_from, date_to.
-- Внутренний запрос считает оплаченные билеты за каждый день, оконная функция
-- SUM OVER (ORDER BY …) добавляет к дню всё, что накопилось до него.
SELECT dep_date,
       tickets_sold,
       revenue,
       sum(revenue) OVER (ORDER BY dep_date) AS running_total
  FROM (
        SELECT f.departure_time::date AS dep_date,
               count(*) AS tickets_sold,
               sum(t.price - t.discount_amount) AS revenue
          FROM tickets t
          JOIN flights f ON f.flight_id = t.flight_id
         WHERE t.status = 'issued'
           AND f.departure_time >= CAST(:date_from AS date)
           AND f.departure_time <  CAST(:date_to AS date) + 1
         GROUP BY f.departure_time::date
       ) AS daily
 ORDER BY dep_date;
