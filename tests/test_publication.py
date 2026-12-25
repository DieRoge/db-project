from uuid import uuid4

import pytest

from test_catalog import client, event, create, org, other, buyer, pytestmark

standard = {"tariff_name": "Стандарт", "ticket_price": 500, "ticket_quota": 8}


def endpoint(event):
    return f"/events/{event['event_id']}"


def publish(client, event, credentials=org, **data):
    return client.post(endpoint(event) + "/publish", auth=credentials, json=data)


def tag(client):
    return create(client, "/tags", {"tag_name": "Музыка" + uuid4().hex})


def test_publish_with_existing_tariff(client, event):
    data = dict(standard, event_id=event["event_id"])
    create(client, "/tariffs", data)
    assert client.get(endpoint(event), auth=buyer).status_code == 404
    assert client.post(endpoint(event) + "/publish", auth=org).json()["status"] == "PUBLISHED"
    assert client.get(endpoint(event), auth=buyer).status_code == 200
    assert publish(client, event).status_code == 409
    assert client.patch(endpoint(event), auth=org, json={"event_name": "X"}).status_code == 409
    assert len(client.get("/tariffs", params={"event_id": event["event_id"]}, auth=buyer).json()) == 1


def test_permissions(client, event):
    for credentials in (other, buyer):
        assert publish(client, event, credentials, tariffs=[standard]).status_code == 403
        assert client.put(endpoint(event)+"/tags", auth=credentials, json={"tag_ids": []}).status_code == 403
    assert client.get("/events?scope=mine", auth=buyer).status_code == 403
    assert publish(client, event).status_code == 422


def test_tag_replace(client, event):
    t = tag(client)
    url = endpoint(event) + "/tags"
    payload = {"tag_ids": [t["tag_id"]]}
    assert client.put(url, auth=org, json=payload).json()["tags"] == [t]
    assert client.put(url, auth=org, json={"tag_ids": [t["tag_id"]]*2}).status_code == 422
    assert client.put(url, auth=org, json={"tag_ids": [2147483647]}).status_code == 422
    assert client.get(endpoint(event), auth=org).json()["tags"] == [t]
    assert client.put(url, auth=org, json={"tag_ids": []}).json()["tags"] == []


def test_rollback_after_insert(client, event):
    t = tag(client)
    url = endpoint(event)
    client.patch(url, auth=org, json={"start_time": "2001-01-01T10:00:00Z"}).raise_for_status()
    assert publish(client, event, tag_ids=[t["tag_id"]], tariffs=[standard]).status_code == 422
    actual = client.get(url, auth=org).json()
    assert actual["status"] == "DRAFT" and actual["tags"] == []
    assert client.get("/tariffs", auth=org, params={"event_id":event["event_id"]}).json() == []


def test_duplicate_rollback_and_quota(client, event):
    half = dict(standard, ticket_quota=5)
    assert publish(client, event, tariffs=[half, half]).status_code == 409
    assert publish(client, event, tariffs=[standard, dict(half, tariff_name="VIP")]).status_code == 422
    assert publish(client, event, tariffs=[half, dict(half, tariff_name="VIP")]).status_code == 200


def test_public_search(client, event):
    a, b = tag(client), tag(client)
    assert publish(client, event, tariffs=[standard], tag_ids=[a["tag_id"], b["tag_id"]]).status_code == 200
    filters = dict(scope="public", tag=a["tag_name"].lower(), q="конц",
                   venue_id=event["venue_id"], date_from="2030-07-12", date_to="2030-07-12")
    rows = client.get("/events", params=filters, auth=buyer).json()
    assert len(rows) == 1 and len(rows[0]["tags"]) == 2
    assert client.get("/events", auth=buyer, params=dict(filters, q="ноябрь")).json() == []
    assert client.get("/events", auth=buyer, params=dict(filters, date_from="2030-07-13")).status_code == 422


def test_sort_pages_timezone(client, event):
    for name in ["Alpha", "Beta"]:
        item = create(client, "/events", dict(event_name=name, venue_id=event["venue_id"],
                                             start_time="2030-07-11T21:00:00Z"))
        assert publish(client, item, tariffs=[standard]).status_code == 200
    filters = dict(venue_id=event["venue_id"], sort="event_name", order="desc",
                   scope="public", date_from="2030-07-12", date_to="2030-07-12", limit=1)
    for offset, name in enumerate(["Beta","Alpha"]):
        result = client.get("/events", auth=buyer, params=dict(filters, offset=offset)).json()
        assert len(result)==1 and result[0]["event_name"] == name
    assert client.get("/events", auth=buyer, params=dict(filters,sort="bad")).status_code==422
