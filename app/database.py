import psycopg

from app.config import settings


def connect() -> psycopg.Connection:
    cfg = settings()
    return psycopg.connect(
        host=cfg.db_host,
        port=cfg.db_port,
        dbname=cfg.db_name,
        user=cfg.db_user,
        password=cfg.db_password.get_secret_value(),
        connect_timeout=3,
    )


def ping() -> bool:
    with connect() as connection:
        return connection.execute("SELECT 1").fetchone() == (1,)
