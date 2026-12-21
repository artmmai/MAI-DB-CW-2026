-- История перелётов пассажира: все его билеты — от ранних рейсов к поздним.
-- Параметры: passport_number.
-- Пассажир узнаётся по паспорту: код брони и место у каждого билета свои.
SELECT f.flight_number,
       dep.iata_code AS departure_iata,
       arr.iata_code AS arrival_iata,
       f.departure_time,
       b.booking_code,
       b.status AS booking_status,
       t.seat_number,
       t.price,
       t.discount_amount,
       t.status AS ticket_status
  FROM passengers p
  JOIN tickets t ON t.passenger_id = p.passenger_id
  JOIN flights f ON f.flight_id = t.flight_id
  JOIN airports dep ON dep.airport_id = f.departure_airport_id
  JOIN airports arr ON arr.airport_id = f.arrival_airport_id
  JOIN bookings b ON b.booking_id = t.booking_id
 WHERE p.passport_number = :passport_number
 ORDER BY f.departure_time, t.ticket_id;
