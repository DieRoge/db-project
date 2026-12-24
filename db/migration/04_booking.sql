-- Бронирование, оплата, возврат и снятие просроченных броней.
BEGIN;

CREATE INDEX idx_tickets_order_id ON public.tickets(order_id, ticket_id);

CREATE FUNCTION public.reserve_order(p_customer_id int, p_tariff_id int, p_qty int)
RETURNS int LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    e public.events%ROWTYPE;
    t public.tariffs%ROWTYPE;
    birthday date;
    event_date date;
    booked_at timestamptz;
    new_id int;
BEGIN
    IF p_qty IS NULL OR p_qty < 1 THEN
        RAISE EXCEPTION 'Количество билетов должно быть положительным' USING ERRCODE = 'PT422';
    END IF;

    SELECT * INTO e FROM public.events
    WHERE event_id = (SELECT event_id FROM public.tariffs WHERE tariff_id = p_tariff_id)
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Тариф не найден' USING ERRCODE = 'PT404';
    END IF;

    SELECT * INTO t FROM public.tariffs
    WHERE tariff_id = p_tariff_id AND event_id = e.event_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Тариф удалён' USING ERRCODE = 'PT404';
    END IF;

    SELECT birth_date INTO birthday FROM public.customers WHERE customer_id = p_customer_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Покупатель не найден' USING ERRCODE = 'PT404';
    END IF;

    -- Время берём после ожидания блокировок.
    booked_at := clock_timestamp();
    event_date := (e.start_time AT TIME ZONE 'Europe/Moscow')::date;

    IF e.status <> 'PUBLISHED' OR p_qty > t.ticket_quota - t.sold_count THEN
        RAISE EXCEPTION 'Продажа закрыта или недостаточно мест' USING ERRCODE = 'PT409';
    END IF;
    IF e.start_time <= booked_at THEN
        RAISE EXCEPTION 'Мероприятие уже началось' USING ERRCODE = 'PT422';
    END IF;
    IF birthday > event_date OR extract(year FROM age(event_date, birthday)) < e.age_restriction THEN
        RAISE EXCEPTION 'Возраст на дату мероприятия недостаточен' USING ERRCODE = 'PT422';
    END IF;
    IF t.ticket_price * p_qty > 9999999999.99 THEN
        RAISE EXCEPTION 'Сумма заказа превышает предел NUMERIC(12,2)' USING ERRCODE = 'PT422';
    END IF;


    UPDATE public.tariffs SET sold_count = sold_count + p_qty WHERE tariff_id = p_tariff_id;

    INSERT INTO public.orders(customer_id, order_total, created_at, expires_at)
    VALUES (p_customer_id, t.ticket_price * p_qty, booked_at, booked_at + interval '15 minutes')
    RETURNING order_id INTO new_id;

    INSERT INTO public.tickets(order_id, tariff_id, code, unit_price)
    SELECT new_id, p_tariff_id, left(replace(gen_random_uuid()::text, '-', ''), 20), t.ticket_price
    FROM generate_series(1, p_qty);

    RETURN new_id;
END;
$$;


CREATE FUNCTION public.change_booking(p_order_id int, p_action text, p_customer_id int)
RETURNS text LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    e public.events%ROWTYPE;
    o public.orders%ROWTYPE;
    tid int;
    qty int;
    expected_status text;
    result text;
BEGIN
    SELECT tariff_id INTO tid FROM public.tickets
    WHERE order_id = p_order_id ORDER BY ticket_id LIMIT 1;

    IF NOT FOUND THEN
        IF EXISTS (SELECT 1 FROM public.orders WHERE order_id = p_order_id) THEN
            RAISE EXCEPTION 'У заказа нет билетов' USING ERRCODE = 'PT409';
        END IF;
        RAISE EXCEPTION 'Заказ не найден' USING ERRCODE = 'PT404';
    END IF;

    SELECT * INTO STRICT e FROM public.events
    WHERE event_id = (SELECT event_id FROM public.tariffs WHERE tariff_id = tid)
    FOR UPDATE;
    PERFORM 1 FROM public.tariffs WHERE tariff_id = tid FOR UPDATE;
    SELECT * INTO STRICT o FROM public.orders WHERE order_id = p_order_id FOR UPDATE;
    PERFORM 1 FROM public.tickets WHERE order_id = p_order_id ORDER BY ticket_id FOR UPDATE;
    GET DIAGNOSTICS qty = ROW_COUNT;

    IF p_action = 'REFUND' THEN
        IF o.customer_id IS DISTINCT FROM p_customer_id THEN
            RAISE EXCEPTION 'Чужой заказ' USING ERRCODE = 'PT403';
        END IF;
        IF o.order_status <> 'PAID' OR e.start_time <= clock_timestamp() THEN
            RAISE EXCEPTION 'Возврат недоступен' USING ERRCODE = 'PT409';
        END IF;
        expected_status := 'ACTIVE';
        result := 'REFUNDED';

    ELSIF p_action IN ('SUCCESS', 'FAILED', 'EXPIRE') THEN
        -- Пока ждали блокировку, другой сеанс мог уже обработать заказ.
        IF p_action = 'EXPIRE' AND (o.order_status <> 'PENDING' OR o.expires_at > clock_timestamp()) THEN
            RETURN NULL;
        END IF;
        IF o.order_status <> 'PENDING' THEN
            RAISE EXCEPTION 'Заказ уже обработан' USING ERRCODE = 'PT409';
        END IF;

        expected_status := 'RESERVED';
        IF p_action = 'SUCCESS' AND o.expires_at > clock_timestamp()
           AND e.status IN ('PUBLISHED', 'SOLD_OUT') AND e.start_time > clock_timestamp() THEN
            result := 'PAID';
        ELSE
            result := 'CANCELLED';
        END IF;
    ELSE
        RAISE EXCEPTION 'Неизвестная операция' USING ERRCODE = 'PT422';
    END IF;

    IF qty = 0 OR EXISTS (
        SELECT 1 FROM public.tickets WHERE order_id = p_order_id
        AND (tariff_id <> tid OR status <> expected_status)
    ) THEN
        RAISE EXCEPTION 'Проверьте тариф и статусы билетов заказа' USING ERRCODE = 'PT409';
    END IF;

    UPDATE public.orders SET order_status = result WHERE order_id = p_order_id;
    UPDATE public.tickets SET status = CASE WHEN result = 'PAID' THEN 'ACTIVE' ELSE 'CANCELLED' END
    WHERE order_id = p_order_id;

    IF result <> 'PAID' THEN
        UPDATE public.tariffs SET sold_count = sold_count - qty WHERE tariff_id = tid;
    END IF;
    RETURN result;
END;
$$;


CREATE FUNCTION public.settle_order(p_order_id int, p_outcome text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF p_outcome IS NULL OR p_outcome NOT IN ('SUCCESS', 'FAILED') THEN
        RAISE EXCEPTION 'Ожидается SUCCESS или FAILED' USING ERRCODE = 'PT422';
    END IF;
    RETURN public.change_booking(p_order_id, p_outcome, NULL);
END;
$$;

CREATE FUNCTION public.refund_order(p_customer_id int, p_order_id int)
RETURNS text LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
    SELECT public.change_booking(p_order_id, 'REFUND', p_customer_id);
$$;


CREATE FUNCTION public.expire_orders()
RETURNS int LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    oid int;
    removed int := 0;
    cutoff timestamptz := clock_timestamp();
BEGIN
    FOR oid IN
        SELECT o.order_id FROM public.orders o
        JOIN public.tickets k ON k.order_id = o.order_id
        JOIN public.tariffs t ON t.tariff_id = k.tariff_id
        WHERE o.order_status = 'PENDING' AND o.expires_at <= cutoff
        GROUP BY t.event_id, t.tariff_id, o.order_id
        ORDER BY t.event_id, t.tariff_id, o.order_id
    LOOP
        IF public.change_booking(oid, 'EXPIRE', NULL) = 'CANCELLED' THEN
            removed := removed + 1;
        END IF;
    END LOOP;
    RETURN removed;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.change_booking(int,text,int), public.expire_orders(),
    public.reserve_order(int,int,int), public.settle_order(int,text), public.refund_order(int,int)
FROM PUBLIC, parter_app;

GRANT EXECUTE ON FUNCTION public.reserve_order(int,int,int), public.settle_order(int,text),
    public.refund_order(int,int) TO parter_app;

COMMIT;
