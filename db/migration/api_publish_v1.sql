-- Applied once by setup_demo after 01_schema.sql. Never replace a teammate's function.
CREATE FUNCTION public.api_publish_event_v1(p_organizer_id integer, p_event_id integer)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    ev public.events%ROWTYPE;
    seats integer;
    allocated bigint;
BEGIN
    SELECT * INTO ev FROM public.events WHERE event_id=p_event_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Missing event' USING ERRCODE='PT404';
    END IF;
    IF ev.organizer_id IS DISTINCT FROM p_organizer_id THEN
        RAISE EXCEPTION 'Wrong owner' USING ERRCODE='PT403';
    END IF;
    IF ev.status <> 'DRAFT' THEN
        RAISE EXCEPTION 'Not a draft' USING ERRCODE='PT409';
    END IF;
    SELECT capacity INTO seats FROM public.venues WHERE venue_id=ev.venue_id FOR SHARE;
    SELECT sum(ticket_quota) INTO allocated FROM public.tariffs WHERE event_id=p_event_id;
    IF seats IS NULL OR allocated IS NULL OR allocated > seats OR ev.start_time <= clock_timestamp() THEN
        RAISE EXCEPTION 'Invalid publication' USING ERRCODE='PT422';
    END IF;
    UPDATE public.events SET status='PUBLISHED' WHERE event_id=p_event_id;
END;
$$;
REVOKE ALL ON FUNCTION public.api_publish_event_v1(integer,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.api_publish_event_v1(integer,integer) TO parter_app;
