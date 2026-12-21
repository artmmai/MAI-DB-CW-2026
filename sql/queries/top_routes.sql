-- Топ маршрутов по месяцам: выручка и её изменение к предыдущему месяцу.
-- Параметры: date_from, date_to, top (сколько маршрутов в месяце, по умолчанию 3).
-- Источник — материализованное представление mv_route_revenue: оно пересчитывается
-- командой POST /api/reports/refresh, а не при каждом изменении билетов.
SELECT month,
       route_rank,
       departure_iata,
       arrival_iata,
       tickets_sold,
       revenue,
       prev_revenue,
       revenue_change_pct
  FROM (
        SELECT r.*,
               row_number() OVER (
                   PARTITION BY month
                   ORDER BY revenue DESC, departure_iata, arrival_iata
               ) AS route_rank
          FROM mv_route_revenue r
         WHERE r.month >= date_trunc('month', CAST(:date_from AS date))
           AND r.month <  date_trunc('month', CAST(:date_to AS date)) + interval '1 month'
       ) AS ranked
 WHERE route_rank <= :top
 ORDER BY month, route_rank;
