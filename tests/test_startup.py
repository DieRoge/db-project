import os
import re

import psycopg
from fastapi.testclient import TestClient

from app import database
from app.main import app

client = TestClient(app)


def test_openapi():
    response = client.get("/openapi.json")
    assert "/health" in response.json()["paths"]


def test_swagger_assets():
    response = client.get("/docs")
    assert response.status_code == 200
    files = re.findall(r'(?:src|href)="([^"]+\.(?:css|js))"', response.text)
    assert len(files) >= 2
    for url in files:
        assert url.startswith("/")
        assert client.get(url).status_code == 200


def test_error_hides_details(monkeypatch):
    def offline():
        raise psycopg.OperationalError("private connection details")

    monkeypatch.setattr(database, "ping", offline)
    response = client.get("/health")
    assert response.status_code == 503
    assert "private" not in response.text


def test_real_database():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_app_role():
    with database.connect() as conn:
        row = conn.execute("""
            SELECT current_database(), current_user, rolsuper, rolcreatedb,
                   rolcreaterole, has_schema_privilege('public', 'CREATE')
            FROM pg_roles WHERE rolname = current_user
        """).fetchone()
        assert row == (os.getenv("TEST_DB_NAME", "mura"), "mura_app", False, False, False, False)
        assert conn.execute("""
            SELECT has_column_privilege('public.events','status','UPDATE'),
                   has_column_privilege('public.tariffs','sold_count','UPDATE'),
                   has_table_privilege('public.orders','INSERT'),
                   has_table_privilege('public.tickets','UPDATE')
        """).fetchone() == (False, False, False, False)
