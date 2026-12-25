import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.auth import session
from app.database import connect
from app.main import app

password = os.getenv("DEMO_PASSWORD")
pytestmark = pytest.mark.skipif(not password, reason="Run scripts/start.ps1 with demo profiles")
org = ("org1@demo.test", password)
other = ("org2@demo.test", password)
buyer = ("buyer1@demo.test", password)


@pytest.fixture()
def client():
    # Keep every test in an outer transaction. A request has its own savepoint.
    with connect() as db, db.transaction(force_rollback=True):
        db.row_factory = dict_row

        def test_session():
            with db.transaction():
                yield db

        app.dependency_overrides[session] = test_session
        try:
            with TestClient(app) as c:
                yield c
        finally:
            del app.dependency_overrides[session]


def venue(capacity=10):
    return dict(venue_name="Зал " + uuid4().hex, address="Москва", capacity=capacity)


def create(c, path, body):
    response = c.post(path, json=body, auth=org)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def event(client):
    v = create(client, "/venues", venue())
    return create(client, "/events", dict(event_name="Концерт", venue_id=v["venue_id"],
                                          start_time="2030-07-12T18:00:00+03:00"))


def test_login(client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", auth=(org[0], "wrong")).status_code == 401
    profile = client.get("/me", auth=org).json()
    assert profile["organizer_id"] and "password_hash" not in profile
    assert client.get("/me", auth=buyer).json()["customer_id"]


def test_venues(client):
    data = venue()
    assert client.post("/venues", auth=buyer, json=data).status_code == 403
    v = create(client, "/venues", data)
    url = f"/venues/{v['venue_id']}"
    assert client.get(url).json() == v
    assert client.post("/venues", auth=org, json=data).status_code == 409
    assert client.patch(url, auth=org, json={"capacity": 11}).json()["capacity"] == 11
    assert client.delete(url, auth=org).status_code == 204
    assert client.get(url).status_code == 404


def test_tags(client):
    data = {"tag_name": uuid4().hex}
    tag = create(client, "/tags", data)
    url = f"/tags/{tag['tag_id']}"
    assert client.get(url).json() == tag
    assert client.post("/tags", auth=org, json=data).status_code == 409
    assert client.patch(url, auth=org, json={"tag_name": uuid4().hex}).status_code == 200
    assert client.delete(url, auth=org).status_code == 204


def test_draft(client, event):
    assert event["status"] == "DRAFT"
    url = f"/events/{event['event_id']}"
    assert client.get(url, auth=org).json().items() >= event.items()
    assert client.get(url, auth=buyer).status_code == 404
    assert client.delete(url, auth=other).status_code == 403
    assert client.patch(url, auth=org, json={"status": "PUBLISHED"}).status_code == 422
    assert client.patch(url, auth=org, json={"description": "Тест"}).status_code == 200
    assert client.delete(f"/venues/{event['venue_id']}", auth=org).status_code == 409
    assert client.delete(url, auth=org).status_code == 204


def test_tariffs(client, event):
    data = dict(event_id=event["event_id"], tariff_name="VIP", ticket_quota=6, ticket_price=500)
    t = create(client, "/tariffs", data)
    url = f"/tariffs/{t['tariff_id']}"
    assert client.get(url, auth=org).json() == t
    assert client.get(url, auth=buyer).status_code == 404
    assert client.delete(url, auth=other).status_code == 403
    assert client.patch(url, auth=org, json={"sold_count": 1}).status_code == 422
    assert client.patch(url, auth=org, json={"ticket_quota": 8}).status_code == 200
    assert client.post("/tariffs", auth=org, json={**data, "tariff_name": "B"}).status_code == 422
    small = create(client, "/venues", venue(5))
    ev = f"/events/{event['event_id']}"
    assert client.patch(ev, auth=org, json={"venue_id": small["venue_id"]}).status_code == 422
    assert client.delete(ev, auth=org).status_code == 409
    assert client.delete(url, auth=org).status_code == 204


def test_lists(client, event):
    for path in ("venues", "tags", "events", "tariffs"):
        res = client.get(f"/{path}?limit=2&offset=0", auth=org)
        assert res.status_code == 200 and len(res.json()) <= 2
    assert client.get("/venues?limit=101").status_code == 422


@pytest.mark.parametrize("data", [{"capacity": 0}, {"venue_name": "  "}, {"capacity": -2}])
def test_bad_input(client, data):
    assert client.post("/venues", auth=org, json={**venue(), **data}).status_code == 422
