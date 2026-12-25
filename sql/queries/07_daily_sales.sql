-- Q7. По дням создания заказов, оплаченных сейчас. Обе границы включены.
CREATE OR REPLACE FUNCTION public.report_daily_sales(p_org integer, p_from date, p_to date,
                                                     p_event integer DEFAULT NULL)
RETURNS TABLE(event_id integer, event_name varchar, sale_day date, tickets_sold bigint,
              revenue numeric, daily_change numeric, cumulative_revenue numeric)
LANGUAGE sql STABLE SECURITY INVOKER AS $$
    WITH daily AS (
        SELECT d.event_id, d.sale_day, count(*) AS qty, sum(d.unit_price) AS amount
        FROM public.v_order_details d
        WHERE d.organizer_id=p_org AND (p_event IS NULL OR d.event_id=p_event)
          AND d.order_status='PAID' AND d.ticket_status IN ('ACTIVE','USED')
          AND d.sale_day BETWEEN p_from AND p_to
        GROUP BY d.event_id, d.sale_day
    ), calendar AS (
        SELECT e.event_id, e.event_name, p_from + n AS sale_day
        FROM public.events e CROSS JOIN generate_series(0,p_to-p_from) AS days(n)
        WHERE e.organizer_id=p_org AND (p_event IS NULL OR e.event_id=p_event)
    ), series AS (
        SELECT c.*, coalesce(d.qty,0) AS qty, coalesce(d.amount,0) AS amount
        FROM calendar c LEFT JOIN daily d USING(event_id,sale_day)
    )
    SELECT s.event_id, s.event_name, s.sale_day, s.qty, s.amount,
           s.amount - lag(s.amount) OVER w, sum(s.amount) OVER w
    FROM series s
    WINDOW w AS (PARTITION BY s.event_id ORDER BY s.sale_day ROWS UNBOUNDED PRECEDING)
$$;
REVOKE ALL ON FUNCTION public.report_daily_sales(integer,date,date,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.report_daily_sales(integer,date,date,integer) TO parter_app;
