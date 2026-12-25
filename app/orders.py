"""One session per request. Business changes belong to PostgreSQL functions."""
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel

from app.auth import DB, User
from app.catalog import Limit, Offset
from app.schemas import Input, Positive

router = APIRouter(prefix="/orders", tags=["Заказы и билеты"])


def customer(user: User) -> int:
    if user.customer_id is None:
        raise HTTPException(403, "Требуется профиль покупателя")
    return user.customer_id


Buyer = Annotated[int, Depends(customer)]
OrderId = Annotated[int, Path(gt=0, le=2147483647)]
Status = Literal["PENDING", "PAID", "CANCELLED", "REFUNDED"]


class Booking(Input):
    tariff_id: Positive
    qty: Positive


class Payment(Input):
    outcome: Literal["SUCCESS", "FAILED"]


class Ticket(BaseModel):
    ticket_id: int
    tariff_id: int
    status: str
    unit_price: Decimal
    code: str | None


class Summary(BaseModel):
    order_id: int
    order_status: Status
    order_total: Decimal
    created_at: datetime
    expires_at: datetime
    tickets_count: int


class Details(Summary):
    tickets: list[Ticket]


def check_owner(db, order_id, buyer):
    # Do not lock orders first. The SQL functions lock event -> tariff -> order.
    row = db.execute("SELECT customer_id FROM public.orders WHERE order_id=%s",
                     (order_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Заказ не найден")
    if row["customer_id"] != buyer:
        raise HTTPException(403, "Чужой заказ")


def details(db, order_id, buyer):
    # A single snapshot for header and tickets. Never disclose a reserved/cancelled code.
    rows = db.execute("""
        SELECT o.order_id, o.order_status, o.order_total, o.created_at, o.expires_at,
               t.ticket_id, t.tariff_id, t.status, t.unit_price,
               CASE WHEN o.order_status='PAID' AND t.status='ACTIVE' THEN t.code END AS code
        FROM public.orders o LEFT JOIN public.tickets t USING(order_id)
        WHERE o.order_id=%s AND o.customer_id=%s ORDER BY t.ticket_id
    """, (order_id, buyer)).fetchall()
    if not rows:
        raise HTTPException(404, "Заказ не найден")
    tickets = [Ticket(**r) for r in rows if r["ticket_id"] is not None]
    return Details(**rows[0], tickets_count=len(tickets), tickets=tickets)


@router.post("", status_code=201, summary="Забронировать билеты на 15 минут")
def reserve(data: Booking, db: DB, buyer: Buyer) -> Details:
    row = db.execute("SELECT public.reserve_order(%s,%s,%s) AS id",
                     (buyer, data.tariff_id, data.qty)).fetchone()
    return details(db, row["id"], buyer)


@router.get("", summary="Мои заказы")
def orders(db: DB, buyer: Buyer, status: Status | None = None,
           limit: Limit = 20, offset: Offset = 0) -> list[Summary]:
    return db.execute("""
        SELECT o.order_id, o.order_status, o.order_total, o.created_at, o.expires_at,
               (SELECT count(*) FROM public.tickets t WHERE t.order_id=o.order_id) AS tickets_count
        FROM public.orders o WHERE customer_id=%s
        AND (%s::text IS NULL OR order_status=%s)
        ORDER BY created_at DESC, order_id DESC LIMIT %s OFFSET %s
    """, (buyer, status, status, limit, offset)).fetchall()


@router.get("/{order_id}", summary="Заказ с билетами")
def get_order(order_id: OrderId, db: DB, buyer: Buyer) -> Details:
    check_owner(db, order_id, buyer)
    return details(db, order_id, buyer)


@router.get("/{order_id}/tickets", summary="Мои билеты по заказу")
def get_tickets(order_id: OrderId, db: DB, buyer: Buyer) -> list[Ticket]:
    return get_order(order_id, db, buyer).tickets


@router.post("/{order_id}/pay", summary="Имитировать результат оплаты",
             responses={409: {"description": "Заказ уже обработан или бронь отменена"}})
def pay(order_id: OrderId, data: Payment, response: Response, db: DB, buyer: Buyer) -> Details:
    """FAILED завершает заказ отменой. Поздний SUCCESS возвращает 409 с отменённым заказом."""
    check_owner(db, order_id, buyer)
    result = db.execute("SELECT public.settle_order(%s,%s) AS status",
                        (order_id, data.outcome)).fetchone()["status"]
    if data.outcome == "SUCCESS" and result == "CANCELLED":
        # An exception here would roll back the release of the quota.
        response.status_code = 409
    return details(db, order_id, buyer)


@router.post("/{order_id}/refund", summary="Вернуть весь оплаченный заказ")
def refund(order_id: OrderId, db: DB, buyer: Buyer) -> Details:
    check_owner(db, order_id, buyer)
    db.execute("SELECT public.refund_order(%s,%s)", (buyer, order_id))
    return details(db, order_id, buyer)
