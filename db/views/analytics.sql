-- Остаток по счётчику. Q5 независимо сверяет его с реальными билетами.
CREATE OR REPLACE VIEW public.v_tariff_availability AS
SELECT e.organizer_id, e.event_id, e.event_name, e.status AS event_status,
       t.tariff_id, t.tariff_name, t.ticket_price, t.ticket_quota, t.sold_count,
       t.ticket_quota - t.sold_count AS available_seats
FROM public.events e JOIN public.tariffs t USING(event_id);

-- Одна строка на билет. Не суммировать order_total на этом уровне.
CREATE OR REPLACE VIEW public.v_order_details AS
SELECT e.organizer_id, e.event_id, e.event_name, t.tariff_id, t.tariff_name,
       o.customer_id, o.order_id, o.order_status, o.created_at, o.order_total,
       (o.created_at AT TIME ZONE 'Europe/Moscow')::date AS sale_day,
       k.ticket_id, k.status AS ticket_status, k.unit_price
FROM public.orders o JOIN public.tickets k USING(order_id)
JOIN public.tariffs t USING(tariff_id) JOIN public.events e USING(event_id);

-- Снимок только дней с продажами. Обновляет владелец, когда это нужно.
CREATE MATERIALIZED VIEW IF NOT EXISTS public.mv_daily_sales AS
SELECT organizer_id, event_id, event_name, sale_day, count(*) AS tickets_sold,
       sum(unit_price) AS revenue
FROM public.v_order_details
WHERE order_status='PAID' AND ticket_status IN ('ACTIVE','USED')
GROUP BY organizer_id, event_id, event_name, sale_day;
CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_sales_org_day_event
    ON public.mv_daily_sales(organizer_id, sale_day, event_id);
GRANT SELECT ON public.v_tariff_availability, public.v_order_details, public.mv_daily_sales TO parter_app;
