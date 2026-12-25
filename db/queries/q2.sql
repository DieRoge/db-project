-- Q2. Что покупатель заказывал за последний месяц?
-- Параметры: покупатель и период. Для примера находим customer_id по email.
-- Одна строка — один заказ. Сумму заказа выводим один раз, независимо от числа билетов.
SELECT o.order_id, o.created_at, e.event_name, t.tariff_name,
       count(*) AS ticket_count, o.order_total, o.order_status
FROM public.orders o
JOIN public.tickets k ON k.order_id = o.order_id
JOIN public.tariffs t ON t.tariff_id = k.tariff_id
JOIN public.events e ON e.event_id = t.event_id
WHERE o.customer_id = (
    SELECT c.customer_id FROM public.customers c
    JOIN public.users u ON u.user_id = c.user_id
    WHERE u.email = 'buyer1@example.test'
)
  AND o.created_at >= now() - interval '1 month'
  AND o.created_at < now()
GROUP BY o.order_id, e.event_id, t.tariff_id
ORDER BY o.created_at DESC, o.order_id DESC;
