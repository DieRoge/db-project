"""Real commits through FastAPI. Administrative fixtures only run in a disposable DB."""
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, datetime
from threading import Barrier

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from test_catalog import org, buyer, create, venue, password

second = ("buyer2@demo.test", password)
pytestmark = pytest.mark.skipif(
    not re.fullmatch("test_[a-f0-9]{32}", os.getenv("TEST_DB_NAME", "")) or
    os.getenv("TEST_DB_NAME") != settings().db_name, reason="Run python -m app.run_tests via setup")


@pytest.fixture()
def admin():
    cfg = settings()
    with psycopg.connect(host=cfg.db_host, port=cfg.db_port, dbname=cfg.db_name,
                         user="parter_owner", password=os.environ["TEST_OWNER_PASSWORD"],
                         autocommit=True) as db:
        yield db


@pytest.fixture()
def api():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def tid(api):
    v = create(api, "/venues", venue(2))
    e = create(api, "/events", dict(event_name="Тест брони", venue_id=v["venue_id"],
                                     start_time="2032-05-01T18:00:00+03:00", age_restriction=18))
    t = create(api, "/tariffs", dict(event_id=e["event_id"], tariff_name="Зал",
                                     ticket_price="250.50", ticket_quota=2))
    api.post(f"/events/{e['event_id']}/publish", auth=org).raise_for_status()
    return t["tariff_id"]


def book(api, tid, qty=2, who=buyer):
    return api.post("/orders", auth=who, json={"tariff_id": tid, "qty": qty})


def pay(api, oid, result="SUCCESS", who=buyer):
    return api.post(f"/orders/{oid}/pay", auth=who, json={"outcome": result})


def state(db, tid):
    return db.execute("""SELECT sold_count, e.status FROM tariffs JOIN events e USING(event_id)
                         WHERE tariff_id=%s""", (tid,)).fetchone()


def counts(db):
    return db.execute("""SELECT (SELECT count(*) FROM orders), (SELECT count(*) FROM tickets),
                                 (SELECT count(*) FROM audit_log)""").fetchone()


def expire_time(db, oid):
    db.execute("""UPDATE orders SET created_at=created_at-interval '16 minutes',
                    expires_at=expires_at-interval '16 minutes' WHERE order_id=%s""", (oid,))


def test_purchase_refund_and_audit(api, tid, admin):
    response = book(api, tid)
    assert response.status_code == 201, response.text
    data = response.json()
    oid = data["order_id"]
    assert data["order_status"] == "PENDING" and data["order_total"] == "501.00"
    assert datetime.fromisoformat(data["expires_at"]) - datetime.fromisoformat(
        data["created_at"]) == timedelta(minutes=15)
    assert data["tickets_count"] == 2 and all(t["code"] is None for t in data["tickets"])
    assert state(admin, tid) == (2, "SOLD_OUT")
    paid = pay(api, oid).json()
    assert paid["order_status"] == "PAID"
    tickets = api.get(f"/orders/{oid}/tickets", auth=buyer).json()
    assert len({t["code"] for t in tickets if t["status"] == "ACTIVE" and t["code"]}) == 2
    assert state(admin, tid) == (2, "SOLD_OUT")
    assert pay(api, oid).status_code == 409
    url = f"/orders/{oid}/refund"
    refunded = api.post(url, auth=buyer).json()
    assert refunded["order_status"] == "REFUNDED"
    assert all(t["status"] == "CANCELLED" and t["code"] is None for t in refunded["tickets"])
    assert api.post(url, auth=buyer).status_code == 409
    assert state(admin, tid) == (0, "PUBLISHED")
    assert admin.execute("""SELECT operation,old_data->>'order_status',new_data->>'order_status'
         FROM audit_log WHERE table_name='orders' AND row_id=%s ORDER BY audit_id""",
                         (oid,)).fetchall() == [
        ("INSERT", None, "PENDING"), ("UPDATE", "PENDING", "PAID"), ("UPDATE", "PAID", "REFUNDED")]
    assert admin.execute("""SELECT count(*) FROM audit_log WHERE table_name='tickets'
        AND (new_data->>'order_id')::int=%s""", (oid,)).fetchone()[0] == 6


def test_access_and_lists(api, tid):
    assert book(api, tid, who=org).status_code == 403
    assert api.get("/orders").status_code == 401
    oid = book(api, tid).json()["order_id"]
    url = f"/orders/{oid}"
    assert api.get(url, auth=second).status_code == 403
    assert api.get(url+"/tickets", auth=second).status_code == 403
    assert pay(api, oid, who=second).status_code == 403
    assert api.post(url+"/refund", auth=second).status_code == 403
    assert api.post(url+"/refund", auth=buyer).status_code == 409
    assert api.get("/orders?status=PENDING&limit=1", auth=buyer).json()[0]["order_id"] == oid
    assert all(r["order_id"] != oid for r in api.get("/orders", auth=second).json())
    assert api.get("/orders/2147483647", auth=buyer).status_code == 404


def test_rejections(api, tid, admin):
    before = counts(admin)
    assert book(api, tid, 0).status_code == 422
    assert book(api, tid, 3).status_code == 409
    assert book(api, 2147483647).status_code == 404
    assert api.post("/orders", auth=buyer, json={"tariff_id":tid,"qty":1,"customer_id":3}).status_code == 422
    admin.execute("""UPDATE customers SET birth_date='2014-05-02' WHERE user_id=
                  (SELECT user_id FROM users WHERE email='buyer2@demo.test')""")
    try:
        assert book(api, tid, who=second).status_code == 422
    finally:
        admin.execute("""UPDATE customers SET birth_date='2000-01-01' WHERE user_id=
                      (SELECT user_id FROM users WHERE email='buyer2@demo.test')""")
    assert counts(admin) == before and state(admin, tid) == (0, "PUBLISHED")


def test_failed_payment(api, tid, admin):
    oid = book(api, tid).json()["order_id"]
    assert pay(api, oid, "UNKNOWN").status_code == 422
    assert pay(api, oid, "FAILED").json()["order_status"] == "CANCELLED"
    assert state(admin, tid) == (0, "PUBLISHED")


def test_late_payment_commits_cancel(api, tid, admin):
    oid = book(api, tid).json()["order_id"]
    expire_time(admin, oid)
    response = pay(api, oid)
    assert response.status_code == 409 and response.json()["order_status"] == "CANCELLED"
    assert api.get(f"/orders/{oid}", auth=buyer).json()["order_status"] == "CANCELLED"
    assert state(admin, tid) == (0, "PUBLISHED")


def test_expire_command(api, tid, admin):
    oid = book(api, tid).json()["order_id"]
    expire_time(admin, oid)
    assert admin.execute("SELECT public.expire_orders()").fetchone() == (1,)
    assert admin.execute("SELECT public.expire_orders()").fetchone() == (0,)
    assert state(admin, tid) == (0, "PUBLISHED")


def test_used_ticket_blocks_refund(api, tid, admin):
    oid = book(api, tid).json()["order_id"]
    pay(api, oid).raise_for_status()
    admin.execute("UPDATE tickets SET status='USED' WHERE ticket_id=(SELECT min(ticket_id) FROM tickets WHERE order_id=%s)", (oid,))
    assert api.post(f"/orders/{oid}/refund", auth=buyer).status_code == 409
    assert state(admin, tid) == (2, "SOLD_OUT")


@pytest.mark.parametrize("operation", ["reserve", "refund"])
def test_mid_operation_rollback(api, tid, admin, operation):
    if operation == "refund":
        oid = book(api, tid).json()["order_id"]
        pay(api, oid).raise_for_status()
    snapshot = counts(admin), state(admin, tid)
    admin.execute("""CREATE FUNCTION public.simulate_failure() RETURNS trigger LANGUAGE plpgsql
                  AS $$ BEGIN RAISE EXCEPTION 'test only' USING ERRCODE='PT409'; END; $$""")
    admin.execute("""CREATE TRIGGER zz_failure AFTER INSERT OR UPDATE ON tickets
                     FOR EACH ROW EXECUTE FUNCTION public.simulate_failure()""")
    try:
        response = book(api, tid) if operation == "reserve" else api.post(f"/orders/{oid}/refund", auth=buyer)
        assert response.status_code == 409
        assert (counts(admin), state(admin, tid)) == snapshot
        if operation == "refund":
            order = api.get(f"/orders/{oid}", auth=buyer).json()
            assert order["order_status"] == "PAID"
            assert all(t["status"] == "ACTIVE" for t in order["tickets"])
    finally:
        admin.execute("DROP TRIGGER zz_failure ON tickets")
        admin.execute("DROP FUNCTION public.simulate_failure()")


def test_last_seat(api, tid, admin):
    book(api, tid, 1).raise_for_status()
    barrier = Barrier(2)
    def attempt(who):
        with TestClient(app) as c:
            barrier.wait(timeout=10)
            return book(c, tid, 1, who).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, (buyer, second))) == [201, 409]
    assert state(admin, tid) == (2, "SOLD_OUT")
    assert admin.execute("SELECT count(*) FROM tickets WHERE tariff_id=%s", (tid,)).fetchone() == (2,)
