-- Запуск в пустой демонстрационной БД после 01–04.
BEGIN;
SET LOCAL TIME ZONE 'Europe/Moscow';
SET LOCAL search_path = public, pg_catalog;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM users) OR EXISTS (SELECT 1 FROM venues)
       OR EXISTS (SELECT 1 FROM tags) OR EXISTS (SELECT 1 FROM audit_log) THEN
        RAISE EXCEPTION 'Для загрузки нужна пустая демонстрационная база';
    END IF;
END;
$$;


INSERT INTO users (email, password_hash) VALUES
    ('org1@example.test', '!disabled'),
    ('org2@example.test', '!disabled');

INSERT INTO users (email, password_hash)
SELECT 'buyer' || i || '@example.test', '!disabled'
FROM generate_series(1, 52) AS i;

INSERT INTO organizers (user_id, company_name, inn) VALUES
    ((SELECT user_id FROM users WHERE email = 'org1@example.test'), 'Афиша', '7700000001'),
    ((SELECT user_id FROM users WHERE email = 'org2@example.test'), 'Новая сцена', '7700000002');

-- Покупателю 51 исполнится 18 в день концерта, покупателю 52 на день позже.
INSERT INTO customers (user_id, customer_name, phone, birth_date)
SELECT u.user_id, 'Покупатель ' || i, '+7900' || lpad(i::text, 7, '0'),
       CASE i
           WHEN 51 THEN (current_date + 14 - interval '18 years')::date
           WHEN 52 THEN (current_date + 14 - interval '18 years')::date + 1
           ELSE date '1985-01-01' + i * 137
       END
FROM generate_series(1, 52) AS i
JOIN users u ON u.email = 'buyer' || i || '@example.test';

-- 2. Справочники
INSERT INTO venues (venue_name, address, capacity) VALUES
    ('Зал 1', 'Москва, Учебная улица, 1', 250),
    ('Зал 2', 'Москва, Учебная улица, 2', 250),
    ('Зал 3', 'Москва, Учебная улица, 3', 250);

INSERT INTO tags (tag_name) VALUES ('Музыка'), ('Театр'), ('Кино'), ('Наука');

-- 3. Мероприятия. По названиям находим реальные ID, даже если они начинаются не с 1.
INSERT INTO events (event_name, organizer_id, venue_id, start_time, age_restriction)
SELECT d.title, o.organizer_id, v.venue_id, current_date + d.days + time '19:00', d.age_limit
FROM (VALUES
    ('Джаз в парке',        'Афиша',       'Зал 1', 11, 0),
    ('Зимняя сцена',        'Новая сцена', 'Зал 2', 12, 0),
    ('Ночной концерт',      'Афиша',       'Зал 3', 13, 0),
    ('Последнее место',     'Новая сцена', 'Зал 1', 14, 18),
    ('Кино под звёздами',   'Афиша',       'Зал 2', 15, 0),
    ('Лекция о космосе',    'Новая сцена', 'Зал 3', 16, 0),
    ('Открытый микрофон',   'Афиша',       'Зал 1', 17, 0),
    ('Репетиция',           'Новая сцена', 'Зал 2', 18, 0)
) AS d(title, company, hall, days, age_limit)
JOIN organizers o ON o.company_name = d.company
JOIN venues v ON v.venue_name = d.hall
ORDER BY d.days;

INSERT INTO event_tags (event_id, tag_id)
SELECT e.event_id, t.tag_id
FROM (VALUES
    ('Джаз в парке', 'Музыка'),
    ('Зимняя сцена', 'Театр'),
    ('Ночной концерт', 'Музыка'),
    ('Последнее место', 'Музыка'),
    ('Кино под звёздами', 'Кино'),
    ('Лекция о космосе', 'Наука'),
    ('Открытый микрофон', 'Музыка'),
    ('Репетиция', 'Театр')
) AS d(title, tag)
JOIN events e ON e.event_name = d.title
JOIN tags t ON t.tag_name = d.tag;

INSERT INTO tariffs (event_id, tariff_name, ticket_price, ticket_quota)
SELECT e.event_id, d.name, d.price, d.quota
FROM (VALUES
    ('Джаз в парке',      'Стандарт', 500, 200),
    ('Зимняя сцена',      'Стандарт', 600, 200),
    ('Ночной концерт',    'Стандарт', 700, 150),
    ('Последнее место',   'Стандарт', 800, 151),
    ('Кино под звёздами', 'Стандарт', 900, 200),
    ('Кино под звёздами', 'VIP',     1800, 25),
    ('Лекция о космосе',  'Стандарт', 1000, 200),
    ('Открытый микрофон', 'Стандарт', 1100, 200)
) AS d(title, name, price, quota)
JOIN events e ON e.event_name = d.title
ORDER BY e.event_id, d.price;

UPDATE events SET status = 'PUBLISHED' WHERE event_name <> 'Репетиция';

-- 4. Для каждого из шести тарифов создаём 100 заказов по два билета.
DO $$
DECLARE
    t record;
    buyer int;
    oid int;
    sale_time timestamptz;
BEGIN
    FOR t IN
        SELECT tariff_id, event_name FROM tariffs JOIN events USING (event_id)
        WHERE tariff_name = 'Стандарт' AND event_name <> 'Открытый микрофон'
        ORDER BY tariff_id
    LOOP
        FOR i IN 1..100 LOOP
            -- Первые 50 покупателей проходят по очереди два раза.
            SELECT customer_id INTO buyer FROM customers
            WHERE customer_name = 'Покупатель ' || (1 + (i - 1) % 50);

            oid := reserve_order(buyer, t.tariff_id, 2);
            IF i <= 15 THEN
                PERFORM settle_order(oid, 'FAILED');
            ELSIF i <= 25 THEN
                PERFORM settle_order(oid, 'SUCCESS');
                PERFORM refund_order(buyer, oid);
            ELSIF i > 95 AND t.event_name IN ('Кино под звёздами', 'Лекция о космосе') THEN
                -- Оставляем пять броней без оплаты. Две из них уже просрочены.
                IF i <= 97 THEN
                    UPDATE orders SET created_at = now() - interval '30 minutes',
                                      expires_at = now() - interval '15 minutes'
                    WHERE order_id = oid;
                END IF;
                CONTINUE;
            ELSE
                PERFORM settle_order(oid, 'SUCCESS');
            END IF;

            -- Распределяем обработанные заказы по разным дням для отчётов.
            sale_time := now() - (8 + i % 24) * interval '1 day' - i * interval '1 minute';
            UPDATE orders SET created_at = sale_time, expires_at = sale_time + interval '15 minutes'
            WHERE order_id = oid;
        END LOOP;
    END LOOP;
END;
$$;

-- 5. Два прошедших мероприятия и использованные билеты
UPDATE events SET status = 'COMPLETED', start_time = current_date - 5 + time '19:00'
WHERE event_name = 'Джаз в парке';
UPDATE events SET status = 'COMPLETED', start_time = current_date - 4 + time '19:00'
WHERE event_name = 'Зимняя сцена';

UPDATE tickets SET status = 'USED'
WHERE status = 'ACTIVE' AND tariff_id IN (
    SELECT tariff_id FROM tariffs JOIN events USING (event_id) WHERE status = 'COMPLETED'
);

DO $$
BEGIN
    IF (SELECT count(*) FROM orders) <> 600 OR (SELECT count(*) FROM tickets) <> 1200
       OR (SELECT count(*) FROM orders WHERE order_status='PAID') <> 440
       OR (SELECT count(*) FROM orders WHERE order_status='PENDING') <> 10
       OR (SELECT count(*) FROM orders WHERE order_status='CANCELLED') <> 90
       OR (SELECT count(*) FROM orders WHERE order_status='REFUNDED') <> 60 THEN
        RAISE EXCEPTION 'Не совпадают контрольные количества';
    END IF;
END;
$$;

SELECT order_status, count(*) AS orders_count, sum(order_total) AS total
FROM orders GROUP BY order_status ORDER BY order_status;
SELECT e.event_name, e.status, t.tariff_id, t.tariff_name, t.ticket_quota, t.sold_count,
       t.ticket_quota-t.sold_count AS free_seats
FROM events e LEFT JOIN tariffs t USING(event_id) ORDER BY e.event_id,t.tariff_id;
COMMIT;
