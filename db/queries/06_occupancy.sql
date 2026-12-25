-- Q6. Какие события достигли порога? Фильтр до округления. Суммы берём по тарифам.
CREATE OR REPLACE FUNCTION public.report_occupancy(p_org integer, p_min numeric DEFAULT 80)
RETURNS TABLE(event_id integer, event_name varchar, event_status text, total_quota bigint,
              occupied bigint, available_seats bigint, occupancy_percent numeric)
LANGUAGE sql STABLE SECURITY INVOKER AS $$
    SELECT v.event_id, v.event_name, v.event_status, sum(v.ticket_quota), sum(v.sold_count),
           sum(v.available_seats), round(100.0*sum(v.sold_count)/nullif(sum(v.ticket_quota),0),2)
    FROM public.v_tariff_availability v
    WHERE v.organizer_id=p_org
    GROUP BY v.event_id, v.event_name, v.event_status
    HAVING 100.0*sum(v.sold_count) >= p_min*sum(v.ticket_quota)
$$;
REVOKE ALL ON FUNCTION public.report_occupancy(integer,numeric) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.report_occupancy(integer,numeric) TO parter_app;
