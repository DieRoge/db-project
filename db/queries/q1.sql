-- Q1. Какие мероприятия с выбранным тегом доступны в заданный период?
-- Параметры: тег и границы периода [начало, конец). Пример: музыка на 30 дней.
-- Одна строка — одно мероприятие, даже если доступно несколько тарифов.
SELECT e.event_id, e.event_name, e.start_time, v.venue_name, v.address
FROM public.events e
JOIN public.venues v ON v.venue_id = e.venue_id
WHERE e.status = 'PUBLISHED'
  AND e.start_time >= now()
  AND e.start_time < now() + interval '30 days'
  AND EXISTS (
      SELECT 1 FROM public.event_tags et
      JOIN public.tags g ON g.tag_id = et.tag_id
      WHERE et.event_id = e.event_id AND g.tag_name = 'Музыка'
  )
  AND EXISTS (
      SELECT 1 FROM public.tariffs t
      WHERE t.event_id = e.event_id AND t.sold_count < t.ticket_quota
  )
ORDER BY e.start_time, e.event_id;
