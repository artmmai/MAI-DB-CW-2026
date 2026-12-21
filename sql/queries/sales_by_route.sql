-- Продажи по маршрутам за период: билеты, выручка, средний чек и доля в выручке.
-- Параметры: date_from, date_to.
-- Три этапа: оплаченные билеты периода → итоги по маршруту → доли от общей выручки.
WITH paid AS (
    SELECT t.price - t.discount_amount AS amount,
           f.departure_airport_id,
           f.arrival_airport_id,
           f.flight_id
      FROM tickets t
      JOIN flights f ON f.flight_id = t.flight_id
     WHERE t.status = 'issued'
       AND f.departure_time >= CAST(:date_from AS date)
       AND f.departure_time <  CAST(:date_to AS date) + 1
),
by_route AS (
    SELECT departure_airport_id,
           arrival_airport_id,
           count(*) AS tickets_sold,
           count(DISTINCT flight_id) AS flights,
           sum(amount) AS revenue,
           avg(amount) AS avg_ticket_price
      FROM paid
     GROUP BY departure_airport_id, arrival_airport_id
),
total AS (
    SELECT sum(revenue) AS revenue FROM by_route
)
SELECT dep.iata_code AS departure_iata,
       arr.iata_code AS arrival_iata,
       r.tickets_sold,
       r.flights,
       r.revenue,
       round(r.avg_ticket_price, 2) AS avg_ticket_price,
       round(100.0 * r.revenue / NULLIF(t.revenue, 0), 2) AS revenue_share
  FROM by_route r
  JOIN airports dep ON dep.airport_id = r.departure_airport_id
  JOIN airports arr ON arr.airport_id = r.arrival_airport_id
 CROSS JOIN total t
 ORDER BY r.revenue DESC, departure_iata, arrival_iata;
