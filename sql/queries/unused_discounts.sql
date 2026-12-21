-- Неиспользованные скидки: действуют сейчас, привязаны к тарифам, но не стоят
-- ни в одном билете.
-- Параметров нет.
-- WHERE отбирает действующие скидки, привязанные хотя бы к одному тарифу,
-- а NOT EXISTS убирает те, что уже стоит в каком-нибудь билете.
SELECT d.discount_id,
       d.name,
       d.discount_type,
       d.discount_value,
       d.end_date,
       count(fd.flight_fare_id) AS linked_fares,
       coalesce(sum(ff.available_seats), 0) AS seats_available
  FROM discounts d
  JOIN fare_discounts fd ON fd.discount_id = d.discount_id
  JOIN flight_fares ff ON ff.flight_fare_id = fd.flight_fare_id
 WHERE now() >= d.start_date
   AND now() <  d.end_date
   AND NOT EXISTS (
           SELECT 1
             FROM tickets t
            WHERE t.discount_id = d.discount_id
       )
 GROUP BY d.discount_id, d.name, d.discount_type, d.discount_value, d.end_date
 ORDER BY d.discount_id;
