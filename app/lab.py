"""Prepare a persistent, separate database for the two-session demonstration."""
import psycopg

from app.config import settings
from app.database import connect
from app.check_partner import script
from app.migrations import install


def main():
    cfg = settings()
    with connect() as server:
        server.autocommit = True
        server.execute("CREATE DATABASE mura_race")
    with psycopg.connect(host=cfg.db_host, port=cfg.db_port, dbname="mura_race",
                         user=cfg.db_user, password=cfg.db_password.get_secret_value()) as db:
        install(db)
        db.autocommit = True
        script(db, "seed/demo.sql")
        db.execute("REFRESH MATERIALIZED VIEW public.mv_daily_sales")
        print("mura_race ready")


if __name__ == "__main__":
    main()
