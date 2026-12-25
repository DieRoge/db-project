-- Q4. У каких опубликованных мероприятий нет оплаченных билетов?
-- Параметры не требуются. Учитываем также мероприятия без заказов.
-- Одна строка — одно мероприятие в продаже без заказов PAID.
SELECT e.event_id, e.event_name, e.start_time, e.organizer_id
FROM public.events e
WHERE e.status = 'PUBLISHED'
  AND NOT EXISTS (
      SELECT 1 FROM public.tariffs t
      JOIN public.tickets k ON k.tariff_id = t.tariff_id
      JOIN public.orders o ON o.order_id = k.order_id
      WHERE t.event_id = e.event_id AND o.order_status = 'PAID'
  )
ORDER BY e.start_time, e.event_id;
