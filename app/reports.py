"""Authenticated, read-only analytics. The organizer always comes from HTTP Basic."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.auth import DB, Owner
from app.catalog import Limit, Offset

router = APIRouter(prefix="/reports", tags=["Отчёты организатора"])
EventId = Annotated[int | None, Query(gt=0, le=2147483647)]


class Event(BaseModel):
    event_id: int
    event_name: str


class Availability(Event):
    tariff_id: int
    tariff_name: str
    ticket_price: Decimal
    ticket_quota: int
    sold_count: int
    occupied: int
    available_seats: int
    counter_matches: bool


class Occupancy(Event):
    event_status: str
    total_quota: int
    occupied: int
    available_seats: int
    occupancy_percent: Decimal


class Sales(Event):
    tickets_sold: int
    revenue: Decimal


class Snapshot(Sales):
    sale_day: date


class Daily(Snapshot):
    daily_change: Decimal | None
    cumulative_revenue: Decimal


class Ranking(Sales):
    position_no: int


def period(start, end):
    end = end or datetime.now(timezone(timedelta(hours=3))).date()
    if start is None:
        start = date.fromordinal(max(1, end.toordinal()-30))
    if not 0 <= (end-start).days < 366:
        raise HTTPException(422, "Период должен включать от 1 до 366 дней")
    return start, end


@router.get("/availability", summary="Q5 · Остатки и сверка счётчиков")
def availability(db: DB, owner: Owner, event_id: EventId = None,
                 limit: Limit = 50, offset: Offset = 0) -> list[Availability]:
    return db.execute("""SELECT * FROM public.report_availability(%s)
        WHERE (%s::integer IS NULL OR event_id=%s)
        ORDER BY event_id, tariff_id LIMIT %s OFFSET %s""",
        (owner, event_id, event_id, limit, offset)).fetchall()


@router.get("/occupancy", summary="Q6 · Заполняемость от заданного процента")
def occupancy(db: DB, owner: Owner, min_percent: Annotated[Decimal, Query(ge=0, le=100)] = Decimal(80),
              limit: Limit = 50, offset: Offset = 0) -> list[Occupancy]:
    return db.execute("""SELECT * FROM public.report_occupancy(%s,%s)
        ORDER BY occupancy_percent DESC, event_id LIMIT %s OFFSET %s""",
        (owner, min_percent, limit, offset)).fetchall()


@router.get("/daily-sales", summary="Q7 · Динамика по событиям с учётом дней без продаж")
def daily_sales(db: DB, owner: Owner, date_from: date | None = None, date_to: date | None = None,
                event_id: EventId = None, limit: Limit = 50, offset: Offset = 0) -> list[Daily]:
    """Дни создания оплаченных заказов по Москве. По умолчанию 31 день, максимум 366.
    Накопление с начала периода, до пагинации. У первого дня изменение равно null."""
    start, end = period(date_from, date_to)
    return db.execute("""SELECT * FROM public.report_daily_sales(%s,%s,%s,%s)
        ORDER BY event_id, sale_day LIMIT %s OFFSET %s""",
        (owner, start, end, event_id, limit, offset)).fetchall()


@router.get("/ranking", summary="Q8 · Рейтинг собственных мероприятий по выручке")
def ranking(db: DB, owner: Owner, limit: Limit = 50, offset: Offset = 0) -> list[Ranking]:
    return db.execute("""SELECT * FROM public.report_event_ranking(%s)
        ORDER BY position_no, event_id LIMIT %s OFFSET %s""",
        (owner, limit, offset)).fetchall()


@router.get("/daily-summary", summary="Сохранённые продажи на момент последнего REFRESH")
def summary(db: DB, owner: Owner, date_from: date | None = None, date_to: date | None = None,
            event_id: EventId = None, limit: Limit = 50, offset: Offset = 0) -> list[Snapshot]:
    """Только дни с продажами. Период по умолчанию 31 день, максимум 366."""
    start, end = period(date_from, date_to)
    return db.execute("""SELECT event_id,event_name,sale_day,tickets_sold,revenue
        FROM public.mv_daily_sales WHERE organizer_id=%s AND sale_day BETWEEN %s AND %s
        AND (%s::integer IS NULL OR event_id=%s)
        ORDER BY event_id, sale_day LIMIT %s OFFSET %s""",
        (owner, start, end, event_id, event_id, limit, offset)).fetchall()
