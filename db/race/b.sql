-- Сеанс B. Запуск в отдельном интерактивном psql: \i /tmp/b.sql
-- Вторая сессия ждёт, пока первая не выполнит COMMIT или ROLLBACK.
\set ON_ERROR_STOP on
\set VERBOSITY verbose
\unset race_order
\unset race_customer
\unset race_tariff
\unset race_free

SELECT c.customer_id AS customer, t.tariff_id AS tariff,
       t.ticket_quota - t.sold_count AS free
FROM public.customers c JOIN public.users u USING (user_id)
CROSS JOIN public.tariffs t JOIN public.events e USING (event_id)
WHERE u.email = 'buyer2@example.test'
  AND e.event_name = 'Последнее место' AND t.tariff_name = 'Стандарт'
\gset race_

-- Это только проверка начальных данных. Решение принимает reserve_order под блокировкой.
SELECT :race_free = 1 AS ready \gset
\if :ready
    BEGIN ISOLATION LEVEL READ COMMITTED;
    SET LOCAL lock_timeout = '2min';
    \echo Сеанс B. Покупатель :race_customer , тариф :race_tariff , свободно до брони :race_free
    SELECT public.reserve_order(:race_customer, :race_tariff, 1) AS race_order \gset
    \echo Создан заказ :race_order . Транзакция остаётся открытой.
    SELECT e.status, t.ticket_quota, t.sold_count, t.ticket_quota - t.sold_count AS free_seats
    FROM public.tariffs t JOIN public.events e USING (event_id)
    WHERE t.tariff_id = :race_tariff;
\else
    \echo Для опыта нужно ровно одно свободное место. Сейчас свободно :race_free
\endif
-- После ошибки PT409 в этой сессии выполните ROLLBACK.
