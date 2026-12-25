-- db/seed/perf.sql. Только отдельная пустая база parter_perf после миграций 001–004.
-- Масштаб 1 = 10 000 мероприятий, 100 000 заказов, 200 000 билетов.
BEGIN;
SET LOCAL TIME ZONE 'Europe/Moscow';
SET LOCAL search_path = public, pg_catalog;

DO $$
BEGIN
    IF current_database() <> 'parter_perf' THEN
        RAISE EXCEPTION 'Подключитесь к parter_perf';
    END IF;
    IF EXISTS (SELECT 1 FROM users) OR EXISTS (SELECT 1 FROM venues)
       OR EXISTS (SELECT 1 FROM tags) OR EXISTS (SELECT 1 FROM audit_log) THEN
        RAISE EXCEPTION 'Загрузка требует пустой базы. Данные не удалены.';
    END IF;
END;
$$;

CREATE TEMP TABLE config (scale int NOT NULL CHECK (scale > 0)) ON COMMIT DROP;
INSERT INTO config VALUES (1); -- измените масштаб здесь

-- Номера покупателей задаём явно, все остальные ключи генерирует PostgreSQL.
INSERT INTO users(email, password_hash) VALUES ('org1@example.test','!disabled');
INSERT INTO organizers(user_id, company_name, inn)
SELECT user_id, 'Афиша', '7700000001' FROM users WHERE email = 'org1@example.test';

INSERT INTO users(email,password_hash)
SELECT 'buyer' || i || '@example.test', '!disabled' FROM generate_series(1,1000) i;
INSERT INTO customers(customer_id,user_id,customer_name,phone,birth_date)
SELECT i, u.user_id, 'Покупатель ' || i, '+7900' || lpad(i::text,7,'0'), DATE '1995-01-01'
FROM generate_series(1,1000) i JOIN users u ON u.email = 'buyer' || i || '@example.test';

INSERT INTO venues(venue_name,address,capacity) VALUES ('Зал','Москва',1000);
INSERT INTO tags(tag_name) VALUES ('Музыка'),('Театр'),('Кино');

INSERT INTO events(event_id,organizer_id,venue_id,event_name,start_time)
SELECT i, o.organizer_id, v.venue_id, 'Событие ' || i,
       now() + (1 + i % 365) * interval '1 day'
FROM config CROSS JOIN generate_series(1,10000 * scale) i
CROSS JOIN organizers o CROSS JOIN venues v;

INSERT INTO event_tags(event_id,tag_id)
SELECT e.event_id,g.tag_id FROM events e JOIN tags g
ON g.tag_name = CASE e.event_id % 3 WHEN 0 THEN 'Музыка' WHEN 1 THEN 'Театр' ELSE 'Кино' END;

-- Технический индекс ускоряет проверки триггеров во время загрузки.
-- Удаляем его до измерения исходных планов.
CREATE INDEX perf_load_event ON tariffs(event_id);
INSERT INTO tariffs(tariff_id,event_id,tariff_name,ticket_price,ticket_quota)
SELECT event_id,event_id,'Стандарт',500 + event_id % 10 * 100,1000 FROM events;
UPDATE events SET status='PUBLISHED';

-- Каждый пятый заказ приходится на популярные события. Последние 10% событий без продаж.
CREATE TEMP TABLE sales ON COMMIT DROP AS
SELECT i AS order_id, 1 + (i-1 + (i-1)/1000 * 13) % 1000 AS customer_id,
       CASE WHEN i % 5 = 0 THEN 1 + (i/5) % (100 * scale)
            ELSE 1 + (i*37::bigint + i/100) % (9000 * scale) END::int AS tariff_id,
       CASE WHEN i % 500 IN (0,1) THEN 'PENDING'
            WHEN i % 10 = 2 THEN 'CANCELLED'
            WHEN i % 10 = 3 THEN 'REFUNDED'
            ELSE 'PAID' END AS order_status,
       CASE WHEN i % 500 = 0 THEN now() - interval '1 hour'
            WHEN i % 500 = 1 THEN now()
            ELSE now() - (1 + i % 181) * interval '1 day' - (i % 1440) * interval '1 minute'
       END AS created_at
FROM config CROSS JOIN generate_series(1,100000 * scale) i;

-- Массовая загрузка готовых заказов вместо вызова API в цикле.
INSERT INTO orders(order_id,customer_id,order_total,order_status,created_at,expires_at)
SELECT s.order_id,s.customer_id,2*t.ticket_price,s.order_status,s.created_at,
       s.created_at + interval '15 minutes'
FROM sales s JOIN tariffs t USING(tariff_id);

INSERT INTO tickets(order_id,tariff_id,code,status,unit_price)
SELECT s.order_id,s.tariff_id,'P' || s.order_id || '-' || n,
       CASE s.order_status WHEN 'PAID' THEN 'ACTIVE' WHEN 'PENDING' THEN 'RESERVED'
            ELSE 'CANCELLED' END, t.ticket_price
FROM sales s JOIN tariffs t USING(tariff_id) CROSS JOIN generate_series(1,2) n;

UPDATE tariffs t SET sold_count = x.occupied
FROM (SELECT tariff_id,count(*) AS occupied FROM tickets
      WHERE status IN ('ACTIVE','RESERVED','USED') GROUP BY tariff_id) x
WHERE t.tariff_id = x.tariff_id;

DROP INDEX perf_load_event;

DO $$
DECLARE
    factor int := (SELECT scale FROM config);
BEGIN
    IF (SELECT count(*) FROM events) <> 10000 * factor
       OR (SELECT count(*) FROM orders) <> 100000 * factor
       OR (SELECT count(*) FROM tickets) <> 200000 * factor THEN
        RAISE EXCEPTION 'Ошибка загрузки данных';
    END IF;
END;
$$;

-- Синхронизируем последовательности для таблиц с явно заданными ID.
SELECT setval(pg_get_serial_sequence('customers','customer_id'),max(customer_id)) FROM customers;
SELECT setval(pg_get_serial_sequence('events','event_id'),max(event_id)) FROM events;
SELECT setval(pg_get_serial_sequence('tariffs','tariff_id'),max(tariff_id)) FROM tariffs;
SELECT setval(pg_get_serial_sequence('orders','order_id'),max(order_id)) FROM orders;
COMMIT;

ANALYZE public.events, public.tariffs, public.tickets, public.orders, public.event_tags,
        public.customers, public.users, public.venues, public.tags;
