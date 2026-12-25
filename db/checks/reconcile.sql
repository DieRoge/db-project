-- Сверка на одном снимке базы после загрузки и после операций.
-- Скрипт только читает данные. Сумма заказа включает отменённые билеты по исходной цене.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL search_path = public, pg_catalog;

SELECT (SELECT count(*) FROM orders) AS orders_count,
       (SELECT count(*) FROM tickets) AS tickets_count,
       count(*) FILTER (WHERE order_status='PENDING' AND expires_at <= now()) AS overdue,
       coalesce(sum(order_total) FILTER (WHERE order_status='PAID'),0) AS revenue
FROM orders;

WITH seats AS (
    SELECT t.tariff_id, t.sold_count, t.ticket_quota,
           count(k.ticket_id) FILTER (WHERE k.status IN ('RESERVED','ACTIVE','USED')) AS occupied
    FROM tariffs t LEFT JOIN tickets k USING(tariff_id)
    GROUP BY t.tariff_id
), amounts AS (
    SELECT o.order_id, o.order_total, sum(k.unit_price) AS actual, count(DISTINCT k.tariff_id) AS rates
    FROM orders o LEFT JOIN tickets k USING(order_id)
    GROUP BY o.order_id
), problems AS (
    SELECT 'Счётчик мест' AS rule, tariff_id AS id FROM seats
    WHERE sold_count <> occupied OR occupied > ticket_quota
    UNION ALL
    SELECT 'Сумма заказа', order_id FROM amounts WHERE order_total IS DISTINCT FROM actual
    UNION ALL
    SELECT 'Один тариф и хотя бы один билет', order_id FROM amounts WHERE rates <> 1
    UNION ALL
    SELECT 'Статус билета', k.ticket_id FROM tickets k JOIN orders o USING(order_id)
    WHERE NOT ((o.order_status='PENDING' AND k.status='RESERVED')
        OR (o.order_status='PAID' AND k.status IN ('ACTIVE','USED'))
        OR (o.order_status IN ('REFUNDED','CANCELLED') AND k.status='CANCELLED'))
    UNION ALL
    SELECT 'Вместимость зала', e.event_id FROM events e
    JOIN venues v USING(venue_id) JOIN tariffs t USING(event_id)
    GROUP BY e.event_id,v.capacity HAVING sum(t.ticket_quota)>v.capacity
    UNION ALL
    SELECT 'Статус продажи', e.event_id FROM events e LEFT JOIN tariffs t USING(event_id)
    WHERE e.status IN ('PUBLISHED','SOLD_OUT')
    GROUP BY e.event_id HAVING count(t.tariff_id)=0
       OR (e.status='SOLD_OUT') <> bool_and(t.ticket_quota=t.sold_count)
)
SELECT CASE WHEN count(*)=0 THEN 'PASS' ELSE 'FAIL' END AS result,
       count(*) AS errors, coalesce(string_agg(id::text, ', ' ORDER BY id),'-') AS ids,
       coalesce(rule,'Все проверки пройдены') AS check_name
FROM problems GROUP BY GROUPING SETS ((rule),())
HAVING rule IS NOT NULL OR count(*)=0;
COMMIT;
