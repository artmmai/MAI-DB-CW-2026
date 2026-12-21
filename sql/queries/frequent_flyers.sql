-- Постоянные пассажиры: не меньше заданного числа оплаченных перелётов за период.
-- Параметры: date_from, date_to, min_flights (по умолчанию 2).
-- Пассажир узнаётся по паспорту: один человек может летать несколькими рейсами.
-- Условие на число перелётов — агрегат, поэтому оно в HAVING.
SELECT p.first_name,
       p.last_name,
       p.passport_number,
       count(*) AS flights,
       sum(t.price - t.discount_amount) AS total_spent
  FROM tickets t
  JOIN passengers p ON p.passenger_id = t.passenger_id
  JOIN flights f ON f.flight_id = t.flight_id
 WHERE t.status = 'issued'
   AND f.departure_time >= CAST(:date_from AS date)
   AND f.departure_time <  CAST(:date_to AS date) + 1
 GROUP BY p.passenger_id, p.first_name, p.last_name, p.passport_number
HAVING count(*) >= :min_flights
 ORDER BY flights DESC, p.last_name, p.first_name, p.passport_number;
