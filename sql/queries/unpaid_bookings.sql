-- Брони без оплаты: ждут дольше заданного числа минут и ни разу не оплачены.
-- Параметры: older_than_minutes (по умолчанию 30).
-- LEFT JOIN соединяет платёж, даже если его статус не совпадает с ожидаемым,
-- а NOT EXISTS отсеивает бронь, по которой деньги когда-либо проходили.
SELECT b.booking_code,
       b.created_at,
       s.ticket_count,
       s.total_amount,
       s.flight_numbers,
       p.status AS payment_status
  FROM bookings b
  JOIN v_booking_summary s ON s.booking_id = b.booking_id
  LEFT JOIN payments p ON p.booking_id = b.booking_id
 WHERE b.status = 'pending'
   AND b.created_at < now() - make_interval(mins => :older_than_minutes)
   AND NOT EXISTS (
           SELECT 1
             FROM payments paid
            WHERE paid.booking_id = b.booking_id
              AND paid.status IN ('succeeded', 'refunded')
       )
 ORDER BY b.created_at, b.booking_code;
