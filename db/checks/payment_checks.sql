-- Проверка оплаты и возврата после миграций 001–004.
-- Запуск целиком в отдельной тестовой БД.
-- expire_orders() проверяет все заказы. Для точного подсчёта нужна БД без других просроченных броней.
-- ROLLBACK удаляет тестовые строки. Значения последовательностей могут увеличиться.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '5s';

CREATE TEMP TABLE results (
    step int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action text, order_id int, order_status text, ticket_status text,
    sold_count int, occupied_tickets int, free_seats int, event_status text
) ON COMMIT DROP;

-- Проверяем не только счётчик, но и фактическое количество занятых билетов.
CREATE FUNCTION pg_temp.check_seats(
    label text, tid int, oid int, expected_order text, expected_ticket text, expected_free int
) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    r record;
    occupied int;
BEGIN
    SELECT t.ticket_quota, t.sold_count, e.status, o.order_status, o.order_total INTO STRICT r
    FROM tariffs t JOIN events e USING (event_id)
    JOIN orders o ON o.order_id = oid
    WHERE t.tariff_id = tid;

    SELECT count(*) INTO occupied FROM tickets
    WHERE tariff_id = tid AND status IN ('RESERVED','ACTIVE','USED');

    IF r.order_status <> expected_order OR r.sold_count <> occupied
       OR r.ticket_quota - r.sold_count <> expected_free
       OR r.status <> (CASE WHEN expected_free = 0 THEN 'SOLD_OUT' ELSE 'PUBLISHED' END)
       OR r.order_total <> 1000 OR NOT EXISTS (
           SELECT 1 FROM tickets WHERE order_id = oid
           HAVING count(*) = 2 AND bool_and(status = expected_ticket AND tariff_id = tid)
              AND sum(unit_price) = r.order_total
       ) THEN
        RAISE EXCEPTION '%: заказ %, статус %, счётчик %, занято по билетам %, ожидалось свободных %',
            label, oid, r.order_status, r.sold_count, occupied, expected_free;
    END IF;

    INSERT INTO pg_temp.results(action, order_id, order_status, ticket_status,
                                sold_count, occupied_tickets, free_seats, event_status)
    VALUES (label, oid, r.order_status, expected_ticket, r.sold_count, occupied,
            r.ticket_quota - r.sold_count, r.status);
END;
$$;

DO $$
DECLARE
    uid int;
    buyer int;
    org int;
    venue int;
    eid int;
    tid int;
    oid int;
    suffix text := lpad((txid_current() % 10000000000)::text, 10, '0');
BEGIN
    IF EXISTS (SELECT 1 FROM orders WHERE order_status = 'PENDING' AND expires_at <= clock_timestamp()) THEN
        RAISE EXCEPTION 'Есть другие просроченные заказы. Запустите проверку в чистой тестовой БД.';
    END IF;

    -- Тестовые данные. Идентификаторы получаем через RETURNING.
    INSERT INTO users(email, password_hash) VALUES ('buyer' || suffix || '@example.test', 'disabled')
    RETURNING user_id INTO uid;
    INSERT INTO customers(user_id, customer_name, phone, birth_date)
    VALUES (uid, 'Покупатель', '+7' || suffix, DATE '1995-01-01') RETURNING customer_id INTO buyer;

    INSERT INTO users(email, password_hash) VALUES ('org' || suffix || '@example.test', 'disabled')
    RETURNING user_id INTO uid;
    INSERT INTO organizers(user_id, company_name, inn)
    VALUES (uid, 'Организатор', suffix) RETURNING organizer_id INTO org;

    INSERT INTO venues(venue_name, address, capacity)
    VALUES ('Тестовый зал', suffix, 2) RETURNING venue_id INTO venue;
    INSERT INTO events(organizer_id, venue_id, event_name, start_time)
    VALUES (org, venue, 'Концерт', now() + interval '7 days') RETURNING event_id INTO eid;
    INSERT INTO tariffs(event_id, tariff_name, ticket_price, ticket_quota)
    VALUES (eid, 'Стандарт', 500, 2) RETURNING tariff_id INTO tid;
    UPDATE events SET status = 'PUBLISHED' WHERE event_id = eid;

    -- 1. Бронь занимает оба места. При оплате повторного списания нет.
    oid := reserve_order(buyer, tid, 2);
    PERFORM pg_temp.check_seats('Бронь', tid, oid, 'PENDING', 'RESERVED', 0);
    IF settle_order(oid, 'SUCCESS') IS DISTINCT FROM 'PAID' THEN
        RAISE EXCEPTION 'Ожидался PAID';
    END IF;
    PERFORM pg_temp.check_seats('Оплата', tid, oid, 'PAID', 'ACTIVE', 0);

    -- 2. Возврат того же заказа.
    IF refund_order(buyer, oid) IS DISTINCT FROM 'REFUNDED' THEN
        RAISE EXCEPTION 'Ожидался REFUNDED';
    END IF;
    PERFORM pg_temp.check_seats('Возврат', tid, oid, 'REFUNDED', 'CANCELLED', 2);

    -- 3. Отказ оплаты проверяем на новом заказе.
    oid := reserve_order(buyer, tid, 2);
    PERFORM pg_temp.check_seats('Бронь перед отказом', tid, oid, 'PENDING', 'RESERVED', 0);
    IF settle_order(oid, 'FAILED') IS DISTINCT FROM 'CANCELLED' THEN
        RAISE EXCEPTION 'Отказ не отменил заказ';
    END IF;
    PERFORM pg_temp.check_seats('Отказ оплаты', tid, oid, 'CANCELLED', 'CANCELLED', 2);

    -- 4. Сдвигаем обе даты на 16 минут, сохраняя интервал из 002.
    oid := reserve_order(buyer, tid, 2);
    PERFORM pg_temp.check_seats('Бронь перед истечением', tid, oid, 'PENDING', 'RESERVED', 0);
    UPDATE orders SET created_at = created_at - interval '16 minutes',
                      expires_at = expires_at - interval '16 minutes'
    WHERE order_id = oid;
    IF expire_orders() IS DISTINCT FROM 1 THEN
        RAISE EXCEPTION 'Ожидалась отмена одной брони';
    END IF;
    PERFORM pg_temp.check_seats('Снятие брони', tid, oid, 'CANCELLED', 'CANCELLED', 2);
    IF expire_orders() IS DISTINCT FROM 0 THEN
        RAISE EXCEPTION 'Повторное снятие брони';
    END IF;
    PERFORM pg_temp.check_seats('Повторная проверка', tid, oid, 'CANCELLED', 'CANCELLED', 2);

    -- 5. Покупатель платит после истечения срока до запуска служебной команды.
    oid := reserve_order(buyer, tid, 2);
    UPDATE orders SET created_at = created_at - interval '16 minutes',
                      expires_at = expires_at - interval '16 minutes'
    WHERE order_id = oid;
    IF settle_order(oid, 'SUCCESS') IS DISTINCT FROM 'CANCELLED' THEN
        RAISE EXCEPTION 'Просроченная оплата должна отменить заказ';
    END IF;
    PERFORM pg_temp.check_seats('Поздняя оплата', tid, oid, 'CANCELLED', 'CANCELLED', 2);
END;
$$;

SELECT * FROM pg_temp.results ORDER BY step;
ROLLBACK;
