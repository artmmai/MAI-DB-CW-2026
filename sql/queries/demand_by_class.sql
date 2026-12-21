-- Спрос по классам обслуживания за период.
-- Параметры: date_from, date_to.
-- Класс приходит из шаблона тарифа, по которому куплен билет. Три этапа:
-- оплаченные билеты → итоги по классу → доли от общего числа и общей выручки.
WITH paid AS (
    SELECT t.price - t.discount_amount AS amount,
           t.flight_fare_id
      FROM tickets t
      JOIN flights f ON f.flight_id = t.flight_id
     WHERE t.status = 'issued'
       AND f.departure_time >= CAST(:date_from AS date)
       AND f.departure_time <  CAST(:date_to AS date) + 1
),
by_class AS (
    SELECT sc.service_class_id,
           sc.name,
           count(*) AS tickets_sold,
           sum(p.amount) AS revenue,
           avg(p.amount) AS avg_ticket_price
      FROM paid p
      JOIN flight_fares ff ON ff.flight_fare_id = p.flight_fare_id
      JOIN ticket_templates tt ON tt.template_id = ff.template_id
      JOIN service_classes sc ON sc.service_class_id = tt.service_class_id
     GROUP BY sc.service_class_id, sc.name
),
total AS (
    SELECT sum(tickets_sold) AS tickets_sold, sum(revenue) AS revenue FROM by_class
)
SELECT c.name AS service_class,
       c.tickets_sold,
       c.revenue,
       round(c.avg_ticket_price, 2) AS avg_ticket_price,
       round(100.0 * c.tickets_sold / NULLIF(t.tickets_sold, 0), 2) AS tickets_share,
       round(100.0 * c.revenue / NULLIF(t.revenue, 0), 2) AS revenue_share
  FROM by_class c
 CROSS JOIN total t
 ORDER BY c.revenue DESC;
