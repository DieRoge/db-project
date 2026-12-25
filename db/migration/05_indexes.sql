-- Q1: поиск по диапазону времени с сортировкой по дате и ID.
CREATE INDEX IF NOT EXISTS idx_events_public_date ON public.events(start_time,event_id)
WHERE status='PUBLISHED';
-- Q2: заказы конкретного покупателя за период.
CREATE INDEX IF NOT EXISTS idx_orders_history ON public.orders(customer_id,created_at DESC);
-- Q3: только заявки, которые ещё могут истечь.
CREATE INDEX IF NOT EXISTS idx_pending_expiry ON public.orders(expires_at,order_id)
WHERE order_status='PENDING';
