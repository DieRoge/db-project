--Срок бронирования
BEGIN;

ALTER TABLE public.orders ADD COLUMN expires_at TIMESTAMPTZ;


CREATE TEMP TABLE orders_before_002 ON COMMIT DROP AS
SELECT order_id, created_at, order_total FROM public.orders;

UPDATE public.orders
SET expires_at = created_at + INTERVAL '15 minutes';

ALTER TABLE public.orders
    ALTER COLUMN expires_at SET NOT NULL,
    ADD CONSTRAINT chk_orders_expiry
        CHECK (expires_at = created_at + INTERVAL '15 minutes');

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_temp.orders_before_002 b
        FULL JOIN public.orders a USING (order_id)
        WHERE b.order_id IS NULL OR a.order_id IS NULL
           OR b.created_at <> a.created_at OR b.order_total <> a.order_total
    ) THEN
        RAISE EXCEPTION 'При миграции изменились данные заказов';
    END IF;
END;
$$;

COMMIT;
