"""Fixed sales for a dedicated organizer. Backdating and REFRESH only in the test database."""
import os
import re
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from test_catalog import buyer, org, password

pytestmark = pytest.mark.skipif(
    not re.fullmatch("test_[a-f0-9]{32}", os.getenv("TEST_DB_NAME", "")) or
    os.getenv("TEST_DB_NAME") != settings().db_name, reason="Use app.run_tests via setup")


@pytest.fixture(scope="module")
def data():
    cfg = settings()
    with psycopg.connect(host=cfg.db_host, port=cfg.db_port, dbname=cfg.db_name,
                         user="parter_owner", password=os.environ["TEST_OWNER_PASSWORD"],
                         autocommit=True) as db, TestClient(app) as api:
        email = "reports-"+uuid4().hex+"@demo.test"
        uid = db.execute("""INSERT INTO users(email,password_hash)
            SELECT %s,password_hash FROM users WHERE email=%s RETURNING user_id""",
                         (email,org[0])).fetchone()[0]
        oid = db.execute("""INSERT INTO organizers(user_id,company_name,inn)
            VALUES (%s,'Контроль','0000123400') RETURNING organizer_id""",(uid,)).fetchone()[0]
        customer = db.execute("""SELECT customer_id FROM customers JOIN users USING(user_id)
                                 WHERE email=%s""",(buyer[0],)).fetchone()[0]
        venue = db.execute("""INSERT INTO venues(venue_name,address,capacity)
                              VALUES ('Тест отчётов','Адрес',30) RETURNING venue_id""").fetchone()[0]

        def event(name, price, quota):
            eid = db.execute("""INSERT INTO events(organizer_id, venue_id, event_name,start_time)
                      VALUES (%s,%s,%s,now()+interval '30 days') RETURNING event_id""",
                      (oid,venue,name)).fetchone()[0]
            tid = db.execute("""INSERT INTO tariffs(event_id, tariff_name, ticket_price,ticket_quota)
                        VALUES (%s,'Зал',%s,%s) RETURNING tariff_id""",(eid,price,quota)).fetchone()[0]
            db.execute("UPDATE events SET status='PUBLISHED' WHERE event_id=%s",(eid,))
            return eid,tid

        a, t = event("Концерт",500,5)
        b, _ = event("Театр",300,3)
        c, _ = event("Выставка",300,3)

        def reserve(qty,day=None):
            order = db.execute("SELECT reserve_order(%s,%s,%s)",(customer,t,qty)).fetchone()[0]
            if day:
                db.execute("SELECT settle_order(%s,'SUCCESS')",(order,))
                db.execute("""UPDATE orders SET created_at=%s::timestamptz,
                         expires_at=%s::timestamptz+interval '15 minutes' WHERE order_id=%s""",
                         (day,day,order))
            return order
        reserve(2,"2025-12-31 21:05:00+00")
        reserve(1,"2026-01-02 12:00:00+03")
        reserve(1)
        db.execute("UPDATE tariffs SET ticket_price=900 WHERE tariff_id=%s",(t,))
        yield api,db,(email,password),a,b,c,customer


def report(data, name, **params):
    response=data[0].get("/reports/"+name,params=params,auth=data[2])
    assert response.status_code==200,response.text
    return response.json()


def test_availability(data):
    rows = report(data,"availability")
    assert [(r["occupied"],r["available_seats"],r["counter_matches"]) for r in rows] == [
        (4,1,True),(0,3,True),(0,3,True)]
    assert len(report(data,"availability",event_id=data[3])) == 1


def test_threshold(data):
    rows=report(data,"occupancy",min_percent=80)
    assert len(rows)==1 and Decimal(rows[0]["occupancy_percent"])==80
    assert report(data,"occupancy",min_percent=80.01)==[]
    assert len(report(data,"occupancy",min_percent=0))==3


def test_moscow_calendar_and_window(data):
    params=dict(event_id=data[3],date_from="2026-01-01",date_to="2026-01-03")
    rows=report(data,"daily-sales",**params)
    assert [r["tickets_sold"] for r in rows]==[2,1,0]
    assert [Decimal(r["revenue"]) for r in rows]==[1000,500,0]
    assert rows[0]["daily_change"] is None
    assert [Decimal(r["daily_change"]) for r in rows[1:]]==[-500,-500]
    assert [Decimal(r["cumulative_revenue"]) for r in rows]==[1000,1500,1500]
    assert report(data,"daily-sales",**params,limit=1,offset=1)==rows[1:2]


def test_ranking_ties_and_price_snapshot(data):
    rows=report(data,"ranking")
    assert [r["position_no"] for r in rows]==[1,2,2]
    assert [Decimal(r["revenue"]) for r in rows]==[1500,0,0]


def test_permissions(data):
    api,_,_,eid,*_=data
    for name in ("availability","occupancy","ranking","daily-sales","daily-summary"):
        url="/reports/"+name
        assert api.get(url).status_code==401
        assert api.get(url,auth=buyer).status_code==403
        rows=api.get(url,auth=org,params={"event_id":eid,"limit":100}).json()
        assert all(r["event_id"]!=eid for r in rows)


def test_invalid_parameters(data):
    api,_,auth,*_=data
    for query in ("occupancy?min_percent=101","ranking?limit=0",
                  "daily-sales?date_from=2026-01-02&date_to=2026-01-01",
                  "daily-summary?date_from=2024-01-01&date_to=2026-01-01"):
        assert api.get("/reports/"+query,auth=auth).status_code==422


def test_snapshot_refresh_and_refund(data):
    api,db,auth,eid,_,_,customer=data
    params=dict(event_id=eid,date_from="2026-01-01",date_to="2026-01-02")
    def total(name):
        return sum(Decimal(r["revenue"]) for r in report(data,name,**params))
    refresh="REFRESH MATERIALIZED VIEW public.mv_daily_sales"
    db.execute(refresh)
    assert total("daily-summary")==1500
    assert api.get("/reports/daily-summary",params=params,auth=org).json()==[]
    with db.transaction(force_rollback=True):
        # No uncommitted changes should be visible in the API.
        assert db.execute("SELECT count(*) FROM mv_daily_sales WHERE event_id=%s",(eid,)).fetchone()[0]==2
    order=db.execute("""SELECT order_id FROM v_order_details WHERE event_id=%s AND
        order_status='PAID' AND sale_day='2026-01-02'""",(eid,)).fetchone()[0]
    # Commit for independent HTTP sessions, restore the dataset for arbitrary test order.
    db.execute("SELECT refund_order(%s,%s)",(customer,order))
    try:
        assert total("daily-sales")==1000 and total("daily-summary")==1500
        db.execute(refresh)
        assert total("daily-summary")==1000
    finally:
        tid=db.execute("SELECT tariff_id FROM tariffs WHERE event_id=%s",(eid,)).fetchone()[0]
        db.execute("UPDATE tariffs SET ticket_price=500 WHERE tariff_id=%s",(tid,))
        new=db.execute("SELECT reserve_order(%s,%s,1)",(customer,tid)).fetchone()[0]
        db.execute("SELECT settle_order(%s,'SUCCESS')",(new,))
        db.execute("""UPDATE orders SET created_at='2026-01-02 12:00:00+03',
                   expires_at='2026-01-02 12:15:00+03' WHERE order_id=%s""",(new,))
        db.execute("UPDATE tariffs SET ticket_price=900 WHERE tariff_id=%s",(tid,))
        db.execute(refresh)
