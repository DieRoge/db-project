"""Verify the team's original scripts only in a freshly created disposable database."""
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql

from app.config import settings
from app.database import connect
from app.migrations import install


def script(db, name):
    path = Path(name) if Path(name).exists() else Path("db") / name
    cursor = db.execute(path.read_text(encoding="utf-8-sig"))
    outputs = []
    while True:
        if cursor.description:
            outputs.append(cursor.fetchall())
        if not cursor.nextset():
            break
    print(name, "OK")
    return outputs


def verify(db):
    install(db)
    # Both tests explicitly roll back. Payment checks require zero overdue orders.
    for file in ("checks/payment_checks.sql", "checks/rollback.sql"):
        print("Проверено сценариев:", len(script(db, file)[-1]))
    script(db, "seed/demo.sql")
    summary, checks = script(db, "checks/reconcile.sql")
    print("Заказы, билеты, просрочено, выручка:", summary[0])
    if not checks or any(row[0] != "PASS" for row in checks):
        raise RuntimeError(checks)
    if summary[0][:2] != (600, 1200) or summary[0][3] != 656000:
        raise RuntimeError("Не совпали контрольные суммы demo.sql")
    db.execute("REFRESH MATERIALIZED VIEW public.mv_daily_sales")
    db.execute("SET ROLE mura_app")
    for oid, title in db.execute("SELECT organizer_id,company_name FROM organizers").fetchall():
        seats = db.execute("SELECT bool_and(counter_matches), sum(occupied) FROM report_availability(%s)",
                           (oid,)).fetchone()
        high = db.execute("SELECT event_name FROM report_occupancy(%s,80)", (oid,)).fetchall()
        totals = db.execute("""SELECT
            (SELECT sum(revenue) FROM report_daily_sales(%s,current_date-40,current_date+1)),
            (SELECT sum(revenue) FROM report_event_ranking(%s)),
            (SELECT sum(revenue) FROM mv_daily_sales WHERE organizer_id=%s)""", (oid,oid,oid)).fetchone()
        expected = {"Афиша": (306000, "Ночной концерт"), "Новая сцена": (350000, "Последнее место")}
        amount, event = expected[title]
        if seats != (True,450) or high != [(event,)] or totals != (amount,amount,amount):
            raise RuntimeError((title, seats, high, totals))
        print(title, "— занято", seats[1], "выручка", totals[0], "порог 80%:", event)
    print("PASS: Q5–Q8, MV и сверка напарника")


def main():
    cfg = settings()
    name = "partner_" + uuid4().hex
    target = sql.Identifier(name)
    with connect() as server:
        server.autocommit = True
        server.execute(sql.SQL("CREATE DATABASE {}").format(target))
        try:
            with psycopg.connect(host=cfg.db_host, port=cfg.db_port, dbname=name,
                                 user=cfg.db_user, password=cfg.db_password.get_secret_value()) as db:
                verify(db)
        finally:
            server.execute(sql.SQL("DROP DATABASE {}").format(target))


if __name__ == "__main__":
    main()
