-- Поиск рейсов с остатком мест: маршрут и дата вылета.
-- Параметры: departure_iata, arrival_iata, date, passengers (по умолчанию 1).
-- У рейса несколько тарифов, поэтому строка результата — тариф, где хватает
-- мест на всю компанию. Отправившиеся рейсы в поиск не попадают.
SELECT f.flight_id,
       f.flight_number,
       dep.iata_code AS departure_iata,
       arr.iata_code AS arrival_iata,
       f.departure_time,
       f.arrival_time,
       ff.flight_fare_id,
       sc.name AS service_class,
       tt.template_name,
       ff.price,
       ff.available_seats
  FROM flights f
  JOIN airports dep ON dep.airport_id = f.departure_airport_id
  JOIN airports arr ON arr.airport_id = f.arrival_airport_id
  JOIN flight_fares ff ON ff.flight_id = f.flight_id
  JOIN ticket_templates tt ON tt.template_id = ff.template_id
  JOIN service_classes sc ON sc.service_class_id = tt.service_class_id
 WHERE dep.iata_code = :departure_iata
   AND arr.iata_code = :arrival_iata
   AND f.departure_time >= CAST(:date AS date)
   AND f.departure_time <  CAST(:date AS date) + 1
   AND f.departure_time >  now()
   AND ff.available_seats >= :passengers
 ORDER BY f.departure_time, ff.price, ff.flight_fare_id;
