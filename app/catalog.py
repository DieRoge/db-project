"""SQL identifiers come from the routes and validated Pydantic field names."""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from psycopg import sql

from app.auth import DB, Owner, User
from app.schemas import Event, EventPatch, Tag, Tariff, TariffPatch, Venue, VenuePatch

router = APIRouter()
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
keys = {"venues": "venue_id", "tags": "tag_id", "events": "event_id", "tariffs": "tariff_id"}


def one(cursor):
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(404, "Запись не найдена")
    return row


def add(db, table, data):
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, data)),
        sql.SQL(", ").join(sql.Placeholder() for _ in data))
    return one(db.execute(statement, tuple(data.values())))


def change(db, table, key, patch):
    values = patch.model_dump(exclude_unset=True)
    fields = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in values)
    statement = sql.SQL("UPDATE {} SET {} WHERE {} = %s RETURNING *").format(
        sql.Identifier(table), fields, sql.Identifier(keys[table]))
    return one(db.execute(statement, (*values.values(), key)))


def remove(db, table, key):
    statement = sql.SQL("DELETE FROM {} WHERE {} = %s RETURNING 1").format(
        sql.Identifier(table), sql.Identifier(keys[table]))
    one(db.execute(statement, (key,)))


def check_reference(db, table, key):
    # Shared reference records have no owner. Only unused records are editable.
    entity, field, links = {
        "venues": ("venues", "venue_id", "events"),
        "tags": ("tags", "tag_id", "event_tags"),
    }[table]
    one(db.execute(f"SELECT 1 FROM {entity} WHERE {field}=%s FOR UPDATE", (key,)))
    if db.execute(f"SELECT 1 FROM {links} WHERE {field}=%s LIMIT 1", (key,)).fetchone():
        raise HTTPException(409, "Запись уже используется мероприятием")


@router.get("/venues", tags=["Площадки"])
def list_venues(db: DB, limit: Limit = 20, offset: Offset = 0):
    return db.execute("SELECT * FROM venues ORDER BY venue_id LIMIT %s OFFSET %s",
                      (limit, offset)).fetchall()


@router.get("/venues/{venue_id}", tags=["Площадки"])
def get_venue(venue_id: int, db: DB):
    return one(db.execute("SELECT * FROM venues WHERE venue_id=%s", (venue_id,)))


@router.post("/venues", tags=["Площадки"], status_code=201)
def create_venue(data: Venue, db: DB, owner: Owner):
    return add(db, "venues", data.model_dump())


@router.patch("/venues/{venue_id}", tags=["Площадки"])
def edit_venue(venue_id: int, data: VenuePatch, db: DB, owner: Owner):
    check_reference(db, "venues", venue_id)
    return change(db, "venues", venue_id, data)


@router.delete("/venues/{venue_id}", tags=["Площадки"], status_code=204)
def delete_venue(venue_id: int, db: DB, owner: Owner):
    check_reference(db, "venues", venue_id)
    remove(db, "venues", venue_id)


@router.get("/tags", tags=["Теги"])
def list_tags(db: DB, limit: Limit = 20, offset: Offset = 0):
    return db.execute("SELECT * FROM tags ORDER BY tag_id LIMIT %s OFFSET %s",
                      (limit, offset)).fetchall()


@router.get("/tags/{tag_id}", tags=["Теги"])
def get_tag(tag_id: int, db: DB):
    return one(db.execute("SELECT * FROM tags WHERE tag_id=%s", (tag_id,)))


@router.post("/tags", tags=["Теги"], status_code=201)
def create_tag(data: Tag, db: DB, owner: Owner):
    return add(db, "tags", data.model_dump())


@router.patch("/tags/{tag_id}", tags=["Теги"])
def edit_tag(tag_id: int, data: Tag, db: DB, owner: Owner):
    check_reference(db, "tags", tag_id)
    return change(db, "tags", tag_id, data)


@router.delete("/tags/{tag_id}", tags=["Теги"], status_code=204)
def delete_tag(tag_id: int, db: DB, owner: Owner):
    check_reference(db, "tags", tag_id)
    remove(db, "tags", tag_id)


def draft(db, event_id, owner):
    event = one(db.execute("SELECT * FROM events WHERE event_id=%s FOR UPDATE", (event_id,)))
    if event["organizer_id"] != owner:
        raise HTTPException(403, "Чужое мероприятие")
    if event["status"] != "DRAFT":
        raise HTTPException(409, "Изменять можно только черновики")
    return event


def room(db, event_id, venue_id, qty=0, exclude=None):
    cap = one(db.execute("SELECT capacity FROM venues WHERE venue_id=%s FOR SHARE",
                         (venue_id,)))["capacity"]
    used = one(db.execute("""SELECT COALESCE(SUM(ticket_quota),0) AS total FROM tariffs
                             WHERE event_id=%s AND tariff_id IS DISTINCT FROM %s""",
                          (event_id, exclude)))["total"]
    if used + qty > cap:
        raise HTTPException(422, "Сумма квот превышает вместимость площадки")


@router.get("/events", tags=["Мероприятия"])
def list_events(db: DB, user: User, limit: Limit = 20, offset: Offset = 0):
    return db.execute("""SELECT * FROM events WHERE organizer_id=%s
                        OR status IN ('PUBLISHED','SOLD_OUT')
                        ORDER BY start_time, event_id LIMIT %s OFFSET %s""",
                      (user.organizer_id, limit, offset)).fetchall()


@router.get("/events/{event_id}", tags=["Мероприятия"])
def get_event(event_id: int, db: DB, user: User):
    return one(db.execute("""SELECT * FROM events WHERE event_id=%s AND
                           (organizer_id=%s OR status IN ('PUBLISHED','SOLD_OUT'))""",
                          (event_id, user.organizer_id)))


@router.post("/events", tags=["Мероприятия"], status_code=201)
def create_event(data: Event, db: DB, owner: Owner):
    return add(db, "events", {**data.model_dump(), "organizer_id": owner})


@router.patch("/events/{event_id}", tags=["Мероприятия"])
def edit_event(event_id: int, data: EventPatch, db: DB, owner: Owner):
    draft(db, event_id, owner)
    if data.venue_id is not None:
        room(db, event_id, data.venue_id)
    return change(db, "events", event_id, data)


@router.delete("/events/{event_id}", tags=["Мероприятия"], status_code=204)
def delete_event(event_id: int, db: DB, owner: Owner):
    draft(db, event_id, owner)
    remove(db, "events", event_id)


@router.get("/tariffs", tags=["Тарифы"])
def list_tariffs(db: DB, user: User, event_id: int | None = None,
                 limit: Limit = 20, offset: Offset = 0):
    return db.execute("""SELECT t.* FROM tariffs t JOIN events e USING(event_id)
                         WHERE (e.organizer_id=%s OR e.status IN ('PUBLISHED','SOLD_OUT'))
                         AND (%s::int IS NULL OR t.event_id=%s)
                         ORDER BY tariff_id LIMIT %s OFFSET %s""",
                      (user.organizer_id, event_id, event_id, limit, offset)).fetchall()


@router.get("/tariffs/{tariff_id}", tags=["Тарифы"])
def get_tariff(tariff_id: int, db: DB, user: User):
    return one(db.execute("""SELECT t.* FROM tariffs t JOIN events e USING(event_id)
        WHERE tariff_id=%s AND (e.organizer_id=%s OR e.status IN ('PUBLISHED','SOLD_OUT'))""",
                          (tariff_id, user.organizer_id)))


@router.post("/tariffs", tags=["Тарифы"], status_code=201)
def create_tariff(data: Tariff, db: DB, owner: Owner):
    event = draft(db, data.event_id, owner)
    room(db, data.event_id, event["venue_id"], data.ticket_quota)
    return add(db, "tariffs", data.model_dump())


def tariff_draft(db, tariff_id, owner):
    row = one(db.execute("SELECT event_id FROM tariffs WHERE tariff_id=%s", (tariff_id,)))
    return draft(db, row["event_id"], owner)


@router.patch("/tariffs/{tariff_id}", tags=["Тарифы"])
def edit_tariff(tariff_id: int, data: TariffPatch, db: DB, owner: Owner):
    event = tariff_draft(db, tariff_id, owner)
    if data.ticket_quota is not None:
        room(db, event["event_id"], event["venue_id"], data.ticket_quota, tariff_id)
    return change(db, "tariffs", tariff_id, data)


@router.delete("/tariffs/{tariff_id}", tags=["Тарифы"], status_code=204)
def delete_tariff(tariff_id: int, db: DB, owner: Owner):
    tariff_draft(db, tariff_id, owner)
    remove(db, "tariffs", tariff_id)
