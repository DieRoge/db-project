-- Q5. Остатки и контроль счётчика. Одна строка на тариф, в том числе без билетов.
CREATE OR REPLACE FUNCTION public.report_availability(p_org integer)
RETURNS TABLE(event_id integer, event_name varchar, tariff_id integer, tariff_name varchar,
              ticket_price numeric, ticket_quota integer, sold_count integer, occupied bigint,
              available_seats bigint, counter_matches boolean)
LANGUAGE sql STABLE SECURITY INVOKER AS $$
    WITH totals AS (
        SELECT v.tariff_id,
               count(k.ticket_id) FILTER (WHERE k.status IN ('RESERVED','ACTIVE','USED')) AS occupied
        FROM public.v_tariff_availability v LEFT JOIN public.tickets k USING(tariff_id)
        WHERE v.organizer_id=p_org
        GROUP BY v.tariff_id
    )
    SELECT v.event_id, v.event_name, v.tariff_id, v.tariff_name,
           v.ticket_price, v.ticket_quota, v.sold_count, a.occupied,
           v.ticket_quota-a.occupied, v.sold_count=a.occupied
    FROM public.v_tariff_availability v JOIN totals a USING(tariff_id)
    WHERE v.organizer_id=p_org
$$;
REVOKE ALL ON FUNCTION public.report_availability(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.report_availability(integer) TO parter_app;
