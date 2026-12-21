-- Недозагруженные рейсы: доля занятых мест ниже порога.
-- Параметры: date_from, date_to, max_load_percent (по умолчанию 30).
-- Занятым место считают и по оплаченному билету (issued), и по брони (reserved).
-- Условие на агрегат живёт в HAVING: фильтровать группы в WHERE нельзя.
SELECT f.flight_id,
       f.flight_number,
       dep.iata_code AS departure_iata,
       arr.iata_code AS arrival_iata,
       f.departure_time,
       a.capacity,
       count(t.ticket_id) FILTER (WHERE t.status IN ('reserved', 'issued')) AS seats_taken,
       round(
           100.0 * count(t.ticket_id) FILTER (WHERE t.status IN ('reserved', 'issued'))
           / a.capacity, 1
       ) AS load_factor
  FROM flights f
  JOIN airports dep ON dep.airport_id = f.departure_airport_id
  JOIN airports arr ON arr.airport_id = f.arrival_airport_id
  JOIN aircraft a ON a.aircraft_id = f.aircraft_id
  LEFT JOIN tickets t ON t.flight_id = f.flight_id
 WHERE f.departure_time >= CAST(:date_from AS date)
   AND f.departure_time <  CAST(:date_to AS date) + 1
 GROUP BY f.flight_id, f.flight_number, dep.iata_code, arr.iata_code,
          f.departure_time, a.capacity
HAVING 100.0 * count(t.ticket_id) FILTER (WHERE t.status IN ('reserved', 'issued'))
       < :max_load_percent * a.capacity
 ORDER BY load_factor, f.departure_time;
