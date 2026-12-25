-- Вставка из исходного теста. Запускать через app.benchmark с откатом.
INSERT INTO orders(customer_id,order_total,created_at,expires_at)
SELECT 1,500,now(),now()+interval '15 minutes' FROM generate_series(1,1000);
