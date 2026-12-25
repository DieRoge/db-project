-- Q3. Какие брони пора снять?
-- Параметр: момент проверки, по умолчанию now().
-- Одна строка — просроченный заказ и количество мест, которые нужно освободить.
SELECT o.order_id, o.customer_id, o.expires_at, count(*) AS seats_to_release
FROM public.orders o
JOIN public.tickets k ON k.order_id = o.order_id
WHERE o.order_status = 'PENDING'
  AND o.expires_at <= now()
  AND k.status = 'RESERVED'
GROUP BY o.order_id
ORDER BY o.expires_at, o.order_id;
