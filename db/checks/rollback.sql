-- Запускать целиком на отдельной тестовой БД после 01–04.
-- Внешний ROLLBACK удаляет тестовые данные и триггер. Номера ID могут пропускаться.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '5s';

CREATE TEMP TABLE results (
    step int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scenario text, result text DEFAULT 'PASS'
) ON COMMIT DROP;

-- Сравниваем строки до и после ошибки, включая записи аудита.
CREATE FUNCTION pg_temp.snapshot_test(buyer int, tid int, eid int, last_log bigint)
RETURNS jsonb LANGUAGE sql AS $$
    SELECT jsonb_build_object(
        'event', (SELECT to_jsonb(e) FROM public.events e WHERE event_id = eid),
        'tariff', (SELECT to_jsonb(t) FROM public.tariffs t WHERE tariff_id = tid),
        'orders', (SELECT jsonb_agg(o ORDER BY order_id) FROM public.orders o WHERE customer_id = buyer),
        'tickets', (SELECT jsonb_agg(k ORDER BY ticket_id) FROM public.tickets k WHERE tariff_id = tid),
        'audit', (SELECT jsonb_agg(a ORDER BY audit_id) FROM public.audit_log a WHERE audit_id > last_log)
    );
$$;

-- AFTER срабатывает после записи билета. Имя zz_ ставит тест после audit_tickets.
CREATE FUNCTION pg_temp.fail_ticket_write() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('parter.test_failure', true) = TG_OP THEN
        RAISE EXCEPTION 'Тестовый сбой при записи билета' USING ERRCODE = 'PT901';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER zz_test_ticket_failure
AFTER INSERT OR UPDATE ON public.tickets
FOR EACH ROW EXECUTE FUNCTION pg_temp.fail_ticket_write();

DO $$
DECLARE
    uid int;
    buyer int;
    org int;
    venue int;
    eid int;
    tid int;
    oid int;
    last_log bigint;
    before_state jsonb;
    suffix text := lpad((txid_current() % 10000000000)::text, 10, '0');
BEGIN
    SELECT coalesce(max(audit_id), 0) INTO last_log FROM audit_log;
    INSERT INTO users(email,password_hash) VALUES ('rb-user' || suffix || '@example.test','disabled')
    RETURNING user_id INTO uid;
    INSERT INTO customers(user_id,customer_name,phone,birth_date)
    VALUES (uid,'Покупатель','+7' || suffix,'1990-01-01') RETURNING customer_id INTO buyer;
    INSERT INTO users(email,password_hash) VALUES ('rb-org' || suffix || '@example.test','disabled')
    RETURNING user_id INTO uid;
    INSERT INTO organizers(user_id,company_name,inn) VALUES (uid,'Организатор',suffix)
    RETURNING organizer_id INTO org;
    INSERT INTO venues(venue_name,address,capacity) VALUES ('Зал',suffix,2) RETURNING venue_id INTO venue;
    INSERT INTO events(organizer_id,venue_id,event_name,start_time)
    VALUES (org,venue,'Проверка отката',now() + interval '7 days') RETURNING event_id INTO eid;
    INSERT INTO tariffs(event_id,tariff_name,ticket_price,ticket_quota)
    VALUES (eid,'Стандарт',500,2) RETURNING tariff_id INTO tid;
    UPDATE events SET status = 'PUBLISHED' WHERE event_id = eid;

    -- Обработчик EXCEPTION откатывает изменения внутри своего блока.
    -- Если ожидаемой ошибки нет, RAISE EXCEPTION останавливает весь тест.
    before_state := pg_temp.snapshot_test(buyer,tid,eid,last_log);
    BEGIN
        PERFORM set_config('parter.test_failure','INSERT',true);
        PERFORM reserve_order(buyer,tid,2);
        RAISE EXCEPTION 'Бронь прошла без тестового сбоя';
    EXCEPTION WHEN SQLSTATE 'PT901' THEN NULL;
    END;
    IF pg_temp.snapshot_test(buyer,tid,eid,last_log) IS DISTINCT FROM before_state THEN
        RAISE EXCEPTION 'Неполный откат бронирования';
    END IF;
    INSERT INTO results(scenario) VALUES ('Сбой брони: два места свободны, заказ и аудит не сохранились');

    BEGIN
        PERFORM reserve_order(buyer,tid,3);
        RAISE EXCEPTION 'Удалось занять три места из двух';
    EXCEPTION WHEN SQLSTATE 'PT409' THEN NULL;
    END;
    IF pg_temp.snapshot_test(buyer,tid,eid,last_log) IS DISTINCT FROM before_state THEN
        RAISE EXCEPTION 'После отказа из-за нехватки мест изменились данные';
    END IF;
    INSERT INTO results(scenario) VALUES ('Бронь трёх мест при двух свободных отклонена');

    BEGIN
        INSERT INTO tariffs(event_id,tariff_name,ticket_price,ticket_quota) VALUES (eid,'VIP',900,1);
        RAISE EXCEPTION 'Превышена вместимость зала';
    EXCEPTION WHEN SQLSTATE 'PT422' THEN NULL;
    END;
    IF (SELECT sum(ticket_quota) FROM tariffs WHERE event_id=eid) <> 2 THEN
        RAISE EXCEPTION 'Лишняя квота сохранилась';
    END IF;
    INSERT INTO results(scenario) VALUES ('Превышение вместимости зала отклонено');

    oid := reserve_order(buyer,tid,2);
    before_state := pg_temp.snapshot_test(buyer,tid,eid,last_log);
    BEGIN
        UPDATE orders SET order_status='REFUNDED' WHERE order_id=oid;
        RAISE EXCEPTION 'Удалось вернуть неоплаченный заказ';
    EXCEPTION WHEN SQLSTATE 'PT409' THEN NULL;
    END;
    IF pg_temp.snapshot_test(buyer,tid,eid,last_log) IS DISTINCT FROM before_state THEN
        RAISE EXCEPTION 'Изменились данные неоплаченного заказа';
    END IF;
    INSERT INTO results(scenario) VALUES ('Переход PENDING -> REFUNDED запрещён');

    IF settle_order(oid,'SUCCESS') IS DISTINCT FROM 'PAID' THEN
        RAISE EXCEPTION 'Не удалось оплатить заказ';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM audit_log WHERE audit_id > last_log AND table_name='orders'
        AND row_id=oid AND operation='UPDATE' AND old_data->>'order_status'='PENDING'
        AND new_data->>'order_status'='PAID')
       OR (SELECT count(DISTINCT row_id) FROM audit_log WHERE audit_id > last_log
           AND table_name='tickets' AND operation='UPDATE' AND old_data->>'status'='RESERVED'
           AND new_data->>'status'='ACTIVE' AND new_data->>'order_id'=oid::text) <> 2 THEN
        RAISE EXCEPTION 'Не найдены записи об оплате заказа и активации двух билетов';
    END IF;
    INSERT INTO results(scenario) VALUES ('В аудите есть оплата и активация двух билетов');

    before_state := pg_temp.snapshot_test(buyer,tid,eid,last_log);
    BEGIN
        PERFORM set_config('parter.test_failure','UPDATE',true);
        PERFORM refund_order(buyer,oid);
        RAISE EXCEPTION 'Возврат прошёл без тестового сбоя';
    EXCEPTION WHEN SQLSTATE 'PT901' THEN NULL;
    END;
    IF pg_temp.snapshot_test(buyer,tid,eid,last_log) IS DISTINCT FROM before_state THEN
        RAISE EXCEPTION 'Неполный откат возврата';
    END IF;
    INSERT INTO results(scenario) VALUES ('Сбой возврата: PAID, два ACTIVE, аудит без изменений');

    IF refund_order(buyer,oid) IS DISTINCT FROM 'REFUNDED' THEN
        RAISE EXCEPTION 'Не удалось повторить возврат без сбоя';
    END IF;
    IF (SELECT sold_count FROM tariffs WHERE tariff_id=tid) <> 0
       OR (SELECT status FROM events WHERE event_id=eid) <> 'PUBLISHED'
       OR (SELECT count(*) FROM tickets WHERE order_id=oid AND status='CANCELLED') <> 2 THEN
        RAISE EXCEPTION 'Ошибка освобождения мест';
    END IF;
    INSERT INTO results(scenario) VALUES ('Возврат без сбоя: оба места снова доступны');
END;
$$;

SELECT * FROM pg_temp.results ORDER BY step;
ROLLBACK;
