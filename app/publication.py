from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query

from app.auth import DB, Owner, User
from app.catalog import Limit, Offset, add, draft, one, room
from app.schemas import Publication, TagSelection

router = APIRouter(prefix="/events", tags=["Мероприятия"])

# One result per event even when it has multiple tags.
SELECT_EVENT = """
SELECT e.*, v.venue_name,
       COALESCE((SELECT json_agg(json_build_object('tag_id', t.tag_id, 'tag_name', t.tag_name)
                                 ORDER BY t.tag_name, t.tag_id)
                 FROM event_tags et JOIN tags t USING (tag_id)
                 WHERE et.event_id=e.event_id), '[]'::json) AS tags
FROM events e JOIN venues v USING (venue_id)
"""
VISIBLE = "(e.status IN ('PUBLISHED','SOLD_OUT') OR e.organizer_id=%s)"


@router.get("", summary="Афиша и свои мероприятия")
def list_events(db: DB, user: User, limit: Limit = 20, offset: Offset = 0,
                q: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
                tag: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
                venue_id: Annotated[int | None, Query(gt=0, le=2147483647)] = None,
                date_from: date | None = None, date_to: date | None = None,
                sort: Literal["start_time", "event_name"] = "start_time",
                order: Literal["asc", "desc"] = "asc",
                scope: Literal["visible", "public", "mine"] = "visible"):
    """q — часть названия. tag — полное название тега. Обе даты включительно по Москве.
    visible — афиша и свои события, public — только афиша, mine — только свои."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "Начальная дата позже конечной")
    clauses, args = [], []
    if scope == "mine":
        if user.organizer_id is None:
            raise HTTPException(403, "Требуется профиль организатора")
        clauses.append("e.organizer_id=%s")
        args.append(user.organizer_id)
    elif scope == "public":
        clauses.append("e.status IN ('PUBLISHED','SOLD_OUT')")
    else:
        clauses.append(VISIBLE)
        args.append(user.organizer_id)
    if q is not None:
        clauses.append("strpos(lower(e.event_name), lower(%s)) > 0")
        args.append(q.strip())
    if tag is not None:
        clauses.append("""EXISTS (SELECT 1 FROM event_tags et JOIN tags t USING(tag_id)
                         WHERE et.event_id=e.event_id AND lower(t.tag_name)=lower(%s))""")
        args.append(tag.strip())
    if venue_id is not None:
        clauses.append("e.venue_id=%s")
        args.append(venue_id)
    if date_from:
        clauses.append("e.start_time >= (%s::date::timestamp AT TIME ZONE 'Europe/Moscow')")
        args.append(date_from)
    if date_to:
        clauses.append("e.start_time < ((%s::date + 1)::timestamp AT TIME ZONE 'Europe/Moscow')")
        args.append(date_to)
    column = {"event_name": "e.event_name", "start_time": "e.start_time"}[sort]
    direction = {"asc": "ASC", "desc": "DESC"}[order]
    query = SELECT_EVENT + " WHERE " + " AND ".join(clauses)
    query += f" ORDER BY {column} {direction}, e.event_id ASC LIMIT %s OFFSET %s"
    return db.execute(query, (*args, limit, offset)).fetchall()


@router.get("/{event_id}", summary="Карточка мероприятия с тегами")
def get_event(event_id: int, db: DB, user: User):
    return one(db.execute(SELECT_EVENT + " WHERE e.event_id=%s AND " + VISIBLE,
                          (event_id, user.organizer_id)))


def replace_tags(db, event_id, ids):
    if ids:
        found = db.execute("SELECT tag_id FROM tags WHERE tag_id=ANY(%s) ORDER BY tag_id FOR KEY SHARE",
                           (ids,)).fetchall()
        if len(found) != len(ids):
            raise HTTPException(422, "В списке есть несуществующий тег")
    db.execute("DELETE FROM event_tags WHERE event_id=%s", (event_id,))
    if ids:
        db.execute("INSERT INTO event_tags(event_id, tag_id) SELECT %s, unnest(%s::integer[])",
                   (event_id, ids))


@router.put("/{event_id}/tags", summary="Заменить теги своего черновика")
def edit_tags(event_id: int, data: TagSelection, db: DB, owner: Owner, user: User):
    draft(db, event_id, owner)
    replace_tags(db, event_id, data.tag_ids)
    return get_event(event_id, db, user)


@router.post("/{event_id}/publish", summary="Опубликовать свой черновик")
def publish(event_id: int, db: DB, owner: Owner, user: User, data: Publication | None = None):
    """Пустое тело сохраняет имеющиеся теги и тарифы. Новые тарифы и теги
    записываются в одной транзакции с публикацией."""
    data = data or Publication()
    event = draft(db, event_id, owner)
    if data.tag_ids is not None:
        replace_tags(db, event_id, data.tag_ids)
    room(db, event_id, event["venue_id"], sum(t.ticket_quota for t in data.tariffs))
    for item in data.tariffs:
        add(db, "tariffs", dict(event_id=event_id, **item.model_dump()))
    if not db.execute("SELECT 1 FROM tariffs WHERE event_id=%s LIMIT 1", (event_id,)).fetchone():
        raise HTTPException(422, "Нужен хотя бы один тариф")
    if not db.execute("SELECT clock_timestamp() < %s AS ok", (event["start_time"],)).fetchone()["ok"]:
        raise HTTPException(422, "Дата начала должна быть в будущем")
    db.execute("SELECT public.api_publish_event_v1(%s,%s)", (owner, event_id))
    return get_event(event_id, db, user)
