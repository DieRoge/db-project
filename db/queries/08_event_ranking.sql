-- Q8. Рейтинг событий внутри организатора. Одинаковая сумма даёт одинаковое место.
CREATE OR REPLACE FUNCTION public.report_event_ranking(p_org integer)
RETURNS TABLE(event_id integer, event_name varchar, tickets_sold bigint, revenue numeric, position_no bigint)
LANGUAGE sql STABLE SECURITY INVOKER AS $$
    WITH paid AS (
        SELECT d.event_id, count(*) AS qty, sum(d.unit_price) AS amount
        FROM public.v_order_details d
        WHERE d.organizer_id=p_org AND d.order_status='PAID' AND d.ticket_status IN ('ACTIVE','USED')
        GROUP BY d.event_id
    ), totals AS (
        SELECT e.organizer_id, e.event_id, e.event_name, coalesce(p.qty,0) AS qty,
               coalesce(p.amount,0) AS amount
        FROM public.events e LEFT JOIN paid p USING(event_id)
        WHERE e.organizer_id=p_org
    )
    SELECT s.event_id, s.event_name, s.qty, s.amount,
           rank() OVER (PARTITION BY s.organizer_id ORDER BY s.amount DESC)
    FROM totals s
$$;
REVOKE ALL ON FUNCTION public.report_event_ranking(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.report_event_ranking(integer) TO parter_app;
