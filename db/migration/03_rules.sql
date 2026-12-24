-- Правила каталога, переходы статусов и аудит
BEGIN;

LOCK TABLE public.events, public.tariffs, public.venues IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (
        SELECT e.event_id
        FROM public.events e JOIN public.venues v USING (venue_id)
        JOIN public.tariffs t USING (event_id)
        GROUP BY e.event_id, v.capacity
        HAVING sum(t.ticket_quota) > v.capacity
    ) THEN
        RAISE EXCEPTION 'До установки триггеров исправьте превышение квот' USING ERRCODE = 'PT422';
    END IF;
END;
$$;



CREATE FUNCTION public.check_venue_capacity() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT e.event_id
        FROM public.events e JOIN public.tariffs t USING (event_id)
        WHERE e.venue_id = NEW.venue_id
        GROUP BY e.event_id
        HAVING sum(t.ticket_quota) > NEW.capacity
    ) THEN
        RAISE EXCEPTION 'Новая вместимость меньше суммы квот' USING ERRCODE = 'PT422';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER check_venue_capacity
BEFORE UPDATE OF capacity ON public.venues
FOR EACH ROW WHEN (NEW.capacity < OLD.capacity)
EXECUTE FUNCTION public.check_venue_capacity();

CREATE FUNCTION public.check_capacity(p_event_id int, p_venue_id int) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    seats int;
    quota bigint;
BEGIN
    SELECT capacity INTO seats FROM public.venues
    WHERE venue_id = p_venue_id FOR SHARE;

    SELECT coalesce(sum(ticket_quota), 0) INTO quota FROM public.tariffs
    WHERE event_id = p_event_id;

    IF quota > seats THEN
        RAISE EXCEPTION 'Сумма квот % превышает вместимость %', quota, seats
            USING ERRCODE = 'PT422';
    END IF;
END;
$$;


CREATE FUNCTION public.check_tariffs() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    eid int;
    venue int;
    state text;
    available boolean;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.event_id <> OLD.event_id THEN
        RAISE EXCEPTION 'Нельзя перенести тариф на другое мероприятие' USING ERRCODE = 'PT409';
    END IF;

    eid := CASE WHEN TG_OP = 'DELETE' THEN OLD.event_id ELSE NEW.event_id END;
    SELECT venue_id, status INTO venue, state FROM public.events
    WHERE event_id = eid FOR NO KEY UPDATE;

    IF TG_OP = 'INSERT' OR (TG_OP = 'UPDATE' AND NEW.ticket_quota <> OLD.ticket_quota) THEN
        PERFORM public.check_capacity(eid, venue);
    END IF;

    IF state IN ('PUBLISHED', 'SOLD_OUT') THEN
        IF NOT EXISTS (SELECT 1 FROM public.tariffs WHERE event_id = eid) THEN
            RAISE EXCEPTION 'Нельзя удалить последний тариф после публикации' USING ERRCODE = 'PT409';
        END IF;

        SELECT EXISTS (
            SELECT 1 FROM public.tariffs WHERE event_id = eid AND sold_count < ticket_quota
        ) INTO available;

        IF state = 'PUBLISHED' AND NOT available THEN
            UPDATE public.events SET status = 'SOLD_OUT' WHERE event_id = eid;
        ELSIF state = 'SOLD_OUT' AND available THEN
            UPDATE public.events SET status = 'PUBLISHED' WHERE event_id = eid;
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER check_tariffs
AFTER INSERT OR DELETE OR UPDATE OF ticket_quota, sold_count, event_id ON public.tariffs
FOR EACH ROW EXECUTE FUNCTION public.check_tariffs();

CREATE FUNCTION public.check_event() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'Можно удалить только черновик' USING ERRCODE = 'PT409';
        END IF;
        RETURN OLD;
    END IF;

    IF TG_OP = 'UPDATE' AND NEW.venue_id <> OLD.venue_id THEN
        PERFORM public.check_capacity(NEW.event_id, NEW.venue_id);
    END IF;

    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'Создайте мероприятие как черновик' USING ERRCODE = 'PT409';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.status IN ('PUBLISHED','SOLD_OUT') AND NEW.start_time <> OLD.start_time
       AND NEW.start_time <= clock_timestamp() THEN
        RAISE EXCEPTION 'Нельзя перенести мероприятие в прошлое' USING ERRCODE = 'PT422';
    END IF;

    IF NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;

    IF OLD.status = 'DRAFT' AND NEW.status = 'PUBLISHED' THEN
        IF NEW.start_time <= clock_timestamp() OR NOT EXISTS (
            SELECT 1 FROM public.tariffs WHERE event_id = NEW.event_id AND sold_count < ticket_quota
        ) THEN
            RAISE EXCEPTION 'Для публикации нужны будущая дата и тариф со свободными местами'
                USING ERRCODE = 'PT422';
        END IF;
        PERFORM public.check_capacity(NEW.event_id, NEW.venue_id);
    ELSIF OLD.status = 'PUBLISHED' AND NEW.status = 'SOLD_OUT' THEN
        IF EXISTS (SELECT 1 FROM public.tariffs WHERE event_id = NEW.event_id AND sold_count < ticket_quota) THEN
            RAISE EXCEPTION 'Ещё есть места' USING ERRCODE = 'PT409';
        END IF;
    ELSIF OLD.status = 'SOLD_OUT' AND NEW.status = 'PUBLISHED' THEN
        IF NOT EXISTS (SELECT 1 FROM public.tariffs WHERE event_id = NEW.event_id AND sold_count < ticket_quota) THEN
            RAISE EXCEPTION 'Свободных мест нет' USING ERRCODE = 'PT409';
        END IF;
    ELSIF OLD.status IN ('PUBLISHED','SOLD_OUT') AND NEW.status = 'COMPLETED' THEN
        IF NEW.start_time > clock_timestamp() THEN
            RAISE EXCEPTION 'Мероприятие ещё не началось' USING ERRCODE = 'PT422';
        END IF;
    ELSIF OLD.status IN ('DRAFT','PUBLISHED','SOLD_OUT') AND NEW.status = 'CANCELLED' THEN
        RETURN NEW;
    ELSE
        RAISE EXCEPTION 'Недопустимый переход мероприятия % -> %', OLD.status, NEW.status
            USING ERRCODE = 'PT409';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER check_event
BEFORE INSERT OR UPDATE OR DELETE ON public.events
FOR EACH ROW EXECUTE FUNCTION public.check_event();


CREATE FUNCTION public.check_order_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.order_status = 'PENDING' AND NEW.order_status IN ('PAID','CANCELLED')
       OR OLD.order_status = 'PAID' AND NEW.order_status = 'REFUNDED' THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Недопустимый переход заказа % -> %', OLD.order_status, NEW.order_status
        USING ERRCODE = 'PT409';
END;
$$;

CREATE TRIGGER check_order_status
BEFORE UPDATE OF order_status ON public.orders
FOR EACH ROW WHEN (OLD.order_status <> NEW.order_status)
EXECUTE FUNCTION public.check_order_status();

CREATE FUNCTION public.check_ticket_status() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    state text;
BEGIN
    SELECT order_status INTO state FROM public.orders WHERE order_id = NEW.order_id;
    IF (OLD.status = 'RESERVED' AND NEW.status = 'ACTIVE' AND state = 'PAID')
       OR (OLD.status = 'RESERVED' AND NEW.status = 'CANCELLED' AND state = 'CANCELLED')
       OR (OLD.status = 'ACTIVE' AND NEW.status = 'USED' AND state = 'PAID')
       OR (OLD.status = 'ACTIVE' AND NEW.status = 'CANCELLED' AND state = 'REFUNDED') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Недопустимый переход билета % -> % при заказе %', OLD.status, NEW.status, state
        USING ERRCODE = 'PT409';
END;
$$;

CREATE TRIGGER check_ticket_status
BEFORE UPDATE OF status ON public.tickets
FOR EACH ROW WHEN (OLD.status <> NEW.status)
EXECUTE FUNCTION public.check_ticket_status();


CREATE TABLE public.audit_log (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    table_name TEXT NOT NULL CHECK (table_name IN ('orders','tickets')),
    operation TEXT NOT NULL CHECK (operation IN ('INSERT','UPDATE','DELETE')),
    row_id int NOT NULL,
    old_data JSONB,
    new_data JSONB
);

CREATE FUNCTION public.write_audit() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    prev JSONB;
    curr JSONB;
BEGIN
    IF TG_OP <> 'INSERT' THEN prev := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN curr := to_jsonb(NEW); END IF;

    -- TG_ARGV[0] содержит имя первичного ключа из CREATE TRIGGER.
    INSERT INTO public.audit_log(table_name, operation, row_id, old_data, new_data)
    VALUES (TG_TABLE_NAME, TG_OP, (coalesce(curr, prev) ->> TG_ARGV[0])::int, prev, curr);
    RETURN NULL;
END;
$$;

CREATE TRIGGER audit_orders
AFTER INSERT OR UPDATE OR DELETE ON public.orders
FOR EACH ROW EXECUTE FUNCTION public.write_audit('order_id');

CREATE TRIGGER audit_tickets
AFTER INSERT OR UPDATE OR DELETE ON public.tickets
FOR EACH ROW EXECUTE FUNCTION public.write_audit('ticket_id');


GRANT UPDATE (status) ON public.events TO parter_app;
REVOKE ALL ON FUNCTION public.check_capacity(int, int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.check_capacity(int, int) TO parter_app;
REVOKE ALL ON public.audit_log FROM PUBLIC, parter_app;

COMMIT;
